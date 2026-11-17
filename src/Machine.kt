import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import java.nio.file.Path

private class Memory(image: ByteArray, private val layout: MemoryLayout) {
    private val ram = ByteBuffer.allocate(layout.ramSize)
        .order(ByteOrder.LITTLE_ENDIAN)
    private val output = ByteArrayOutputStream()
    var access = ""
        private set

    init {
        require(image.size in (ENTRY + WORD_BYTES)..layout.ramSize) {
            "Invalid image size: ${image.size}"
        }
        ram.put(0, image)
    }

    fun readWord(address: Int): Int {
        checkWordAddress(address)
        access = "read32[${layout.hexAddress(address)}]"
        return ram.getInt(address)
    }

    fun readByte(address: Int): Int {
        require(address in 0 until layout.ramSize) {
            "Invalid byte address: ${layout.hexAddress(address)}"
        }
        access = "read8[${layout.hexAddress(address)}]"
        return ram.get(address).toInt() and 0xff
    }

    fun writeWord(address: Int, value: Int) {
        if (address == layout.outputPort) {
            output.write(value and 0xff)
            access = "out=0x%02x".format(value and 0xff)
        } else {
            checkWordAddress(address)
            ram.putInt(address, value)
            access = "write32[${layout.hexAddress(address)}]=$value"
        }
    }

    fun beginTick() {
        access = ""
    }

    fun output(): ByteArray = output.toByteArray()

    private fun checkWordAddress(address: Int) {
        require(address in 0..layout.ramSize - WORD_BYTES) {
            "Invalid word address: ${layout.hexAddress(address)}"
        }
    }
}

private enum class Stage { IF, ID, EX }


class Machine(
    image: ByteArray,
    private val layout: MemoryLayout = MemoryLayout.DEFAULT,
) {
    private val memory = Memory(image, layout)
    private val stackFloor = image.size
    private var stage = Stage.IF
    private var pc = ENTRY
    private var sp = layout.ramSize
    private var acc = 0
    private var instructionAddress = ENTRY
    private var instructionWord = 0
    private var decoded = Instruction(Opcode.HALT)
    var ticks = 0
        private set
    var halted = false
        private set

    fun tick(): String {
        check(!halted) { "Machine has halted" }
        ticks++
        memory.beginTick()
        val currentStage = stage
        val action = when (currentStage) {
            Stage.IF -> {
                require(pc % WORD_BYTES == 0) { "Unaligned instruction address: ${layout.hexAddress(pc)}" }
                instructionAddress = pc
                instructionWord = memory.readWord(pc)
                pc += WORD_BYTES
                stage = Stage.ID
                "%08x".format(instructionWord)
            }
            Stage.ID -> {
                decoded = Instruction.decode(instructionWord)
                stage = Stage.EX
                decoded.disassemble(layout)
            }
            Stage.EX -> {
                execute(decoded)
                stage = Stage.IF
                decoded.disassemble(layout)
            }
        }
        return buildString {
            append(
                // The longest representation of a command is 18 chars long.
                "%4d %s @%s %-18s PC=%s ACC=%d SP=%s".format(
                    ticks,
                    currentStage,
                    layout.hexAddress(instructionAddress),
                    action,
                    layout.hexAddress(pc),
                    acc,
                    layout.hexAddress(sp),
                )
            )
            if (memory.access.isNotEmpty()) append(" ${memory.access}")
        }
    }

    fun output(): ByteArray = memory.output()

    private fun execute(instruction: Instruction) {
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
            Opcode.JMP -> pc = argument
            Opcode.JZ -> if (acc == 0) pc = argument
            Opcode.CALL -> {
                moveStack(-WORD_BYTES)
                memory.writeWord(sp, pc)
                pc = argument
            }
            Opcode.RET -> {
                require(sp <= layout.ramSize - WORD_BYTES) { "Return address missing from stack" }
                pc = memory.readWord(sp)
                moveStack(WORD_BYTES)
            }
            Opcode.ADJSP -> moveStack(argument)
        }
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
    val (layout, positional) = parseMemoryOption(args)

    require(positional.size in 1..2) {
        "Usage: MachineKt IMAGE [MAX_TICKS] [--memory-size=BYTES]"
    }

    val maxTicks = positional.getOrNull(1)?.toInt() ?: 10_000
    require(maxTicks >= 0) { "MAX_TICKS must be non-negative" }

    val machine = Machine(
        image = Files.readAllBytes(Path.of(positional[0])),
        layout = layout,
    )

    while (!machine.halted && machine.ticks < maxTicks) {
        System.err.println(machine.tick())
    }
    if (!machine.halted) System.err.println("Paused after ${machine.ticks} ticks")

    System.out.write(machine.output())
    System.out.flush()
}
