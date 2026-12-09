import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import java.nio.file.Path

enum class ExecutionMode { SEQUENTIAL, PIPELINE }

private enum class Stage { IF, ID, EX, IRQ }

private class Memory(image: ByteArray, private val layout: MemoryLayout, private val input: InputDevice) {
    private val ram = ByteBuffer.allocate(layout.ramSize)
        .order(ByteOrder.LITTLE_ENDIAN)
    private val output = ByteArrayOutputStream()
    var access = ""
        private set
    var owner: Stage? = null
        private set
    private var writtenBytes: IntRange = IntRange.EMPTY

    init {
        require(image.size in (ENTRY + WORD_BYTES)..layout.ramSize) {
            "Invalid image size: ${image.size}"
        }
        ram.put(0, image)
    }

    fun fetchWord(address: Int): Int {
        claim(Stage.IF)
        require(address % WORD_BYTES == 0) { "Unaligned instruction address: ${layout.hexAddress(address)}" }
        require(address !in INPUT_VECTOR until ENTRY) { "Input IRQ vector is not executable" }
        return readRamWord(address)
    }

    fun readVector(): Int {
        claim(Stage.IRQ)
        return readRamWord(INPUT_VECTOR)
    }

    fun readWord(address: Int): Int {
        claim(Stage.EX)
        return if (address == layout.inputPort) readInput(address) else readRamWord(address)
    }

    private fun readRamWord(address: Int): Int {
        checkWordAddress(address)
        access = "read32[${layout.hexAddress(address)}]"
        return ram.getInt(address)
    }

    fun readByte(address: Int): Int {
        claim(Stage.EX)
        if (address == layout.inputPort) return readInput(address)
        require(address in 0 until layout.ramSize) {
            "Invalid byte address: ${layout.hexAddress(address)}"
        }
        access = "read8[${layout.hexAddress(address)}]"
        return ram.get(address).toInt() and 0xff
    }

    private fun readInput(address: Int): Int {
        val byte = input.read()
        access = "in[${layout.hexAddress(address)}]=0x%02x".format(byte)
        return byte
    }

    fun writeByte(address: Int, value: Int) {
        claim(Stage.EX)
        require(address in 0 until layout.ramSize) { "Invalid byte address: ${layout.hexAddress(address)}" }
        require(address !in INPUT_VECTOR until ENTRY) { "Input IRQ vector is read-only" }
        ram.put(address, value.toByte())
        writtenBytes = address..address
        access = "write8[${layout.hexAddress(address)}]=${value and 0xff}"
    }

    fun writeWord(address: Int, value: Int) {
        claim(Stage.EX)
        if (address == layout.outputPort) {
            output.write(value and 0xff)
            access = "out=0x%02x".format(value and 0xff)
        } else {
            checkWordAddress(address)
            require(address !in INPUT_VECTOR until ENTRY) { "Input IRQ vector is read-only" }
            ram.putInt(address, value)
            writtenBytes = address until address + WORD_BYTES
            access = "write32[${layout.hexAddress(address)}]=$value"
        }
    }

    fun beginTick() {
        access = ""
        owner = null
        writtenBytes = IntRange.EMPTY
    }

    fun output(): ByteArray = output.toByteArray()

    fun overwroteInstruction(pc: Int): Boolean = !writtenBytes.isEmpty() && writtenBytes.first < pc + WORD_BYTES && pc <= writtenBytes.last

    private fun claim(stage: Stage) {
        check(owner == null) { "Memory already in use by $owner, requested by $stage" }
        owner = stage
    }

    private fun checkWordAddress(address: Int) {
        require(address in 0..layout.ramSize - WORD_BYTES) {
            "Invalid word address: ${layout.hexAddress(address)}"
        }
    }
}

// A speculative fetch or decode fault travels with its instruction until EX.
private data class PipelineSlot<T>(val pc: Int, val value: Result<T>)

private fun <T> pipelineSlot(pc: Int, read: () -> T): PipelineSlot<T> {
    val value = try {
        Result.success(read())
    } catch (error: IllegalArgumentException) {
        Result.failure(error)
    }
    return PipelineSlot(pc, value)
}

private data class ExecutionResult(val nextPc: Int, val redirect: Boolean)

private data class InterruptContext(val pc: Int, val acc: Int, val ar: Int)

data class ListedInstruction(val word: Int, val source: String)

private fun readListing(path: Path): Map<Int, ListedInstruction> {
    if (!Files.isRegularFile(path)) return emptyMap()
    val instructionLine = Regex("""0x([0-9a-f]+) - ([0-9a-f]{8}) - [A-Z][A-Z0-9]*[^\r\n]*?  src=(.+)""")
    return buildMap {
        Files.newBufferedReader(path).useLines { lines ->
            for (line in lines) {
                val (address, word, source) = instructionLine.matchEntire(line)?.destructured ?: continue
                put(address.toInt(16), ListedInstruction(word.toUInt(16).toInt(), source))
            }
        }
    }
}

class Machine(
    image: ByteArray,
    private val layout: MemoryLayout = MemoryLayout.DEFAULT,
    inputEvents: List<InputEvent> = emptyList(),
    private val mode: ExecutionMode = ExecutionMode.PIPELINE,
    private val listing: Map<Int, ListedInstruction> = emptyMap(),
) {
    private val input = InputDevice(inputEvents)
    private val memory = Memory(image, layout, input)
    private var interrupted: InterruptContext? = null
    private val stackFloor = image.size
    private var stage = Stage.IF
    private var fetchPc = ENTRY
    private var ifId: PipelineSlot<Int>? = null
    private var idEx: PipelineSlot<Instruction>? = null
    private var sp = layout.ramSize
    private var acc = 0
    private var ar = 0
    private var stagePc = ENTRY
    private var instructionWord = 0
    private var decoded = Instruction(Opcode.HALT)
    var ticks = 0
        private set
    var retired = 0
        private set
    var halted = false
        private set

    fun tick(): String {
        check(!halted) { "Machine has halted" }
        ticks++
        memory.beginTick()
        val arrivals = input.arrive(ticks)
        return when (mode) {
            ExecutionMode.SEQUENTIAL -> tickSequential(arrivals)
            ExecutionMode.PIPELINE -> tickPipeline(arrivals)
        }
    }

    private fun tickSequential(arrivals: String): String {
        val inHandler = interrupted != null
        val currentStage = if (stage == Stage.IF && input.pending && !inHandler) Stage.IRQ else stage
        val action = when (currentStage) {
            Stage.IRQ -> {
                stagePc = fetchPc
                fetchPc = enterInterrupt(returnPc = fetchPc)
                "accept IRQ"
            }
            Stage.IF -> {
                stagePc = fetchPc
                instructionWord = memory.fetchWord(fetchPc)
                fetchPc += WORD_BYTES
                stage = Stage.ID
                "%08x".format(instructionWord)
            }
            Stage.ID -> {
                decoded = Instruction.decode(instructionWord)
                stage = Stage.EX
                decoded.disassemble(layout)
            }
            Stage.EX -> {
                fetchPc = execute(stagePc, decoded).nextPc
                retired++
                stage = Stage.IF
                decoded.disassemble(layout)
            }
        }
        return buildString {
            append(
                // The longest representation of a command is 18 chars long.
                "%4d %s @%s %-18s PC=%s ACC=%d AR=%s SP=%s".format(
                    ticks,
                    currentStage,
                    layout.hexAddress(stagePc),
                    action,
                    layout.hexAddress(fetchPc),
                    acc,
                    layout.hexAddress(ar),
                    layout.hexAddress(sp),
                ),
            )
            append(arrivals)
            if (currentStage == Stage.IRQ || inHandler) append(" irq")
            if (memory.access.isNotEmpty()) append(" ${memory.access}")
            if (currentStage == Stage.EX) appendSource(stagePc, instructionWord)
        }
    }

    fun output(): ByteArray = memory.output()

    private fun tickPipeline(arrivals: String): String {
        val fetchAddress = fetchPc
        val current = idEx
        val fetched = ifId
        val inHandler = interrupted != null
        val decoding = fetched?.let { pipelineSlot(it.pc) { Instruction.decode(it.value.getOrThrow()) } }
        val result = current?.let { slot ->
            val instruction = slot.value.getOrElse { error ->
                throw IllegalArgumentException("Instruction at ${layout.hexAddress(slot.pc)}: ${error.message}", error)
            }
            execute(slot.pc, instruction).also { retired++ }
        }
        // EX may consume the last byte or re-enable IRQs on IRET. HALT needs no check here: it is in EX, so no vector is read.
        val irq = interrupted == null && input.pending
        val fetchFault = fetched?.value?.isFailure == true
        val fetching = if (!irq && !fetchFault && memory.owner == null) {
            pipelineSlot(fetchAddress) { memory.fetchWord(fetchAddress) }
        } else {
            null
        }

        val returnPc = fetched?.pc ?: fetchAddress
        val (nextPc, flushReason) = when {
            halted -> fetchAddress to "halt"
            // Both slots are flushed. The pending byte keeps IRQ asserted for the vector read.
            irq && result != null -> result.nextPc to "irq"
            irq -> enterInterrupt(returnPc) to "irq"
            result?.redirect == true -> result.nextPc to "redirect"
            fetched != null && memory.overwroteInstruction(fetched.pc) -> fetched.pc to "refetch"
            fetching != null -> (fetchAddress + WORD_BYTES) to null
            else -> fetchAddress to null
        }

        // Both stage registers latch their new inputs on the same edge.
        ifId = if (flushReason == null) fetching else null
        idEx = if (flushReason == null) decoding else null
        fetchPc = nextPc

        return buildString {
            append("%4d IF=".format(ticks))
            when {
                irq -> append("blocked(CU:irq)")
                fetchFault -> append("blocked(CU:fetch-fault)")
                fetching == null -> append("wait")
                else -> append("@${layout.hexAddress(fetchAddress)}")
            }
            append(" ID=${describe(decoding)} EX=${describe(current)}")
            append(" bus=${memory.owner ?: "-"}")
            if (memory.access.isNotEmpty()) append(" ${memory.access}")
            if (flushReason != null) append(" flush=$flushReason IF/ID=- ID/EX=-")
            append(" PC=${layout.hexAddress(fetchPc)} ACC=$acc AR=${layout.hexAddress(ar)} SP=${layout.hexAddress(sp)}")
            append(arrivals)
            if (memory.owner == Stage.IRQ) append(" accept IRQ return=${layout.hexAddress(returnPc)}")
            if (inHandler) append(" irq")
            if (current != null) appendSource(current.pc, current.value.getOrThrow().encode())
        }
    }

    private fun StringBuilder.appendSource(pc: Int, word: Int) {
        val entry = listing[pc] ?: return
        if (entry.word == word) append("  src=${entry.source}")
    }

    private fun describe(slot: PipelineSlot<Instruction>?): String {
        if (slot == null) return "-"
        val action = slot.value.getOrNull()?.disassemble(layout) ?: "fault"
        return "@${layout.hexAddress(slot.pc)} $action"
    }

    // A bad vector is not checked here: the fetch from it faults, as in the processor.
    private fun enterInterrupt(returnPc: Int): Int {
        val handler = memory.readVector()
        interrupted = InterruptContext(returnPc, acc, ar)
        return handler
    }

    private fun execute(instructionPc: Int, instruction: Instruction): ExecutionResult {
        val fallThrough = instructionPc + WORD_BYTES
        val argument = instruction.argument

        when (instruction.opcode) {
            Opcode.HALT -> halted = true
            Opcode.LDI -> acc = argument
            Opcode.LDW -> acc = memory.readWord(acc)
            Opcode.LDB -> acc = memory.readByte(acc)
            Opcode.ST -> memory.writeWord(argument, acc)
            Opcode.LDF -> acc = memory.readWord(sp + argument)
            Opcode.STF -> memory.writeWord(sp + argument, acc)
            Opcode.ADDI -> acc += argument
            Opcode.ADDF -> acc += memory.readWord(sp + argument)
            Opcode.SUBF -> acc -= memory.readWord(sp + argument)
            Opcode.MULF -> acc *= memory.readWord(sp + argument)
            Opcode.JMP -> return ExecutionResult(argument, redirect = true)
            Opcode.JZ -> if (acc == 0) return ExecutionResult(argument, redirect = true)
            Opcode.CALL -> {
                moveStack(-WORD_BYTES)
                memory.writeWord(sp, fallThrough)
                return ExecutionResult(argument, redirect = true)
            }
            Opcode.RET -> {
                require(sp <= layout.ramSize - WORD_BYTES) { "Return address missing from stack" }
                val returnPc = memory.readWord(sp)
                moveStack(WORD_BYTES)
                return ExecutionResult(returnPc, redirect = true)
            }
            Opcode.ADJSP -> moveStack(argument)
            Opcode.SETAR -> ar = acc
            Opcode.STBAR -> memory.writeByte(ar, acc)
            Opcode.STWAR -> memory.writeWord(ar, acc)
            Opcode.IRET -> {
                val saved = checkNotNull(interrupted) { "IRET outside an interrupt handler" }
                acc = saved.acc
                ar = saved.ar
                interrupted = null
                return ExecutionResult(saved.pc, redirect = true)
            }
        }
        return ExecutionResult(fallThrough, redirect = false)
    }

    private fun moveStack(offset: Int) {
        val address = sp + offset
        require(address in stackFloor..layout.ramSize) {
            "Invalid stack pointer: ${layout.hexAddress(address)}"
        }
        sp = address
    }
}

fun main(args: Array<String>) {
    val (inputOptions, remaining) = args.partition { it.startsWith("--input=") }
    require(inputOptions.size <= 1) { "Specify --input only once" }
    val (modeOptions, other) = remaining.partition { it.startsWith("--mode=") }
    require(modeOptions.size <= 1) { "Specify --mode only once" }
    val mode = when (val name = modeOptions.singleOrNull()?.substringAfter('=')) {
        "sequential" -> ExecutionMode.SEQUENTIAL
        null, "pipeline" -> ExecutionMode.PIPELINE
        else -> throw IllegalArgumentException("Unknown execution mode: $name")
    }
    val (stats, memoryArgs) = other.partition { it == "--stats" }
    require(stats.size <= 1) { "Specify --stats only once" }
    val (layout, positional) = parseMemoryOption(memoryArgs.toTypedArray())

    require(positional.size in 1..2) {
        "Usage: MachineKt IMAGE [MAX_TICKS] [--memory-size=BYTES] [--input=FILE] [--mode=sequential|pipeline] [--stats]"
    }

    val maxTicks = positional.getOrNull(1)?.toInt() ?: 10_000
    require(maxTicks >= 0) { "MAX_TICKS must be non-negative" }

    val machine = Machine(
        image = Files.readAllBytes(Path.of(positional[0])),
        layout = layout,
        mode = mode,
        listing = readListing(Path.of("${positional[0]}.lst")),
        inputEvents = inputOptions.singleOrNull()?.let {
            readInputSchedule(Path.of(it.substringAfter('=')))
        }.orEmpty(),
    )

    while (!machine.halted && machine.ticks < maxTicks) {
        System.err.println(machine.tick())
    }
    if (!machine.halted) System.err.println("Paused after ${machine.ticks} ticks")

    if (stats.isNotEmpty()) System.err.println("ticks=${machine.ticks} retired=${machine.retired}")

    System.out.write(machine.output())
    System.out.flush()
}
