import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import java.nio.file.Path

data class Compilation(val image: ByteArray, val listing: String, val ast: String)

private class Label(var address: Int? = null) {
    fun resolve(): Int = checkNotNull(address) { "Unresolved label" }
}

private data class Operation(
    val opcode: Opcode,
    val argument: Int,
    val target: Label?,
    val source: String,
) {
    fun resolve() = Instruction(opcode, target?.resolve() ?: argument)
}

private data class Data(val label: Label, val bytes: ByteArray)

private class Frame {
    private val locals = mutableMapOf<String, Int>()
    var size = 0
        private set

    fun allocate(): Int {
        val offset = size
        size += WORD_BYTES
        return offset
    }

    fun declare(name: String): Int {
        require(name !in locals) { "Duplicate variable: $name" }
        return allocate().also { locals[name] = it }
    }

    fun offset(name: String): Int = requireNotNull(locals[name]) { "Unknown variable: $name" }

    fun contains(name: String): Boolean = name in locals

    fun block(body: () -> Unit) {
        val outer = locals.keys.toSet()
        body()
        locals.keys.retainAll(outer)
    }
}

private class Compiler(private val layout: MemoryLayout, private val sourceName: String) {
    private var currentSource = "<generated> | main prologue"

    private fun sourceLabel(fragment: SourceFragment): String {
        val text = fragment.text.replace("\n", "\\n")
        return "$sourceName:${fragment.line}:${fragment.column} | $text"
    }

    private val operations = mutableListOf<Operation>()
    private val data = mutableListOf<Data>()
    private val functions = mutableMapOf<String, Label>()
    private val buffers = mutableMapOf<String, Label>()

    fun compile(program: Program): Compilation {
        require(program.buffers.sumOf { it.size.toLong() } < layout.ramSize) { "Buffers exceed RAM size" }
        for (buffer in program.buffers) {
            require(buffer.name !in buffers) { "Duplicate buffer: ${buffer.name}" }
            buffers[buffer.name] = staticData(ByteArray(buffer.size))
        }
        val reservedNames = setOf("load_byte", "load_word", "put_byte", "store_byte", "store_word")
        for (function in program.functions) {
            require(function.name !in functions && function.name !in reservedNames) {
                "Duplicate or reserved function name: ${function.name}"
            }
            functions[function.name] = Label()
        }
        val mainFrameSize = compileBody(program.body, emptyList(), Opcode.HALT)
        var maxCallSize = 0
        for (function in program.functions) {
            bind(functions.getValue(function.name))
            currentSource = sourceLabel(function.header)
            val frameSize = compileBody(function.body, function.parameters, Opcode.RET)
            maxCallSize = maxOf(maxCallSize, (function.parameters.size + 1) * WORD_BYTES + frameSize)
        }
        val handlerAddress = program.inputHandler?.let { handler ->
            currentSource = sourceLabel(handler.header)
            val entry = address()

            loadNumber(layout.inputPort)
            emit(Opcode.LDB)
            compileBody(handler.body, listOf(handler.parameter), Opcode.IRET)
            entry
        }

        var imageSize = address()
        for (item in data) {
            item.label.address = imageSize
            imageSize += item.bytes.size
        }
        require(imageSize <= layout.ramSize) { "Program image exceeds RAM size" }
        val availableStack = layout.ramSize - imageSize
        val requiredStack = mainFrameSize + maxCallSize
        require(requiredStack <= availableStack) {
            "Stack needs $requiredStack bytes, only $availableStack available"
        }
        val image = ByteBuffer.allocate(imageSize).order(ByteOrder.LITTLE_ENDIAN)
        val listing = buildString {
            val vectorLocation = layout.hexAddress(INPUT_VECTOR)
            if (handlerAddress == null) {
                appendLine("$vectorLocation - 00000000 - reserved")
            } else {
                image.putInt(INPUT_VECTOR, handlerAddress)
                appendLine("%s - %08x - input IRQ vector".format(vectorLocation, handlerAddress))
            }
            for ((index, operation) in operations.withIndex()) {
                val location = ENTRY + index * WORD_BYTES
                val instruction = operation.resolve()
                val word = instruction.encode()
                image.putInt(location, word)
                appendLine(
                    "%s - %08x - %s  src=%s".format(
                        layout.hexAddress(location),
                        word,
                        instruction.disassemble(layout),
                        operation.source,
                    ),
                )
            }
            for (item in data) {
                val location = item.label.resolve()
                image.put(location, item.bytes)
                appendLine(
                    "${layout.hexAddress(location)} - ${item.bytes.toHexString()}" +
                        " - data (bytes in memory order)",
                )
            }
        }
        return Compilation(image.array(), listing, program.tree())
    }

    private fun compileBody(statements: List<LocatedStatement>, parameters: List<String>, exit: Opcode): Int {
        val frame = Frame()

        val epilogue = Label()

        val prologue = operations.size
        emit(Opcode.ADJSP)

        if (exit == Opcode.IRET) emit(Opcode.STF, frame.declare(parameters.single()))
        val stackParameters = if (exit == Opcode.RET) parameters else emptyList()

        var paramLoadOffset = operations.size

        stackParameters.forEachIndexed { index, paramName ->
            emit(Opcode.LDF, index * WORD_BYTES)
            emit(Opcode.STF, frame.declare(paramName))
        }

        compileStatements(statements, frame, epilogue)

        operations[prologue] = operations[prologue].copy(argument = -frame.size)
        if (exit == Opcode.HALT) currentSource = "<generated> | main epilogue"

        bind(epilogue)
        emit(Opcode.ADJSP, frame.size)
        emit(exit)

        repeat(stackParameters.size) {
            operations[paramLoadOffset] = operations[paramLoadOffset].copy(
                argument = operations[paramLoadOffset].argument + frame.size + WORD_BYTES,
            )
            paramLoadOffset += 2
        }

        return frame.size
    }

    private fun compileStatements(statements: List<LocatedStatement>, frame: Frame, returnLabel: Label) {
        val enclosingSource = currentSource
        for ((statement, source) in statements) {
            currentSource = sourceLabel(source)
            when (statement) {
                is Statement.Let -> {
                    expression(statement.value, frame)
                    emit(Opcode.STF, frame.declare(statement.name))
                }
                is Statement.Assign -> {
                    expression(statement.value, frame)
                    emit(Opcode.STF, frame.offset(statement.name))
                }
                is Statement.Store -> {
                    expression(statement.address, frame)
                    emit(Opcode.SETAR)
                    expression(statement.value, frame)
                    emit(if (statement.byte) Opcode.STBAR else Opcode.STWAR)
                }
                is Statement.If -> {
                    val otherwise = Label()
                    expression(statement.condition, frame)
                    emit(Opcode.JZ, target = otherwise)
                    frame.block { compileStatements(statement.thenBody, frame, returnLabel) }
                    if (statement.elseBody.isEmpty()) {
                        bind(otherwise)
                    } else {
                        val end = Label()
                        emit(Opcode.JMP, target = end)
                        bind(otherwise)
                        frame.block { compileStatements(statement.elseBody, frame, returnLabel) }
                        bind(end)
                    }
                }
                is Statement.Invoke -> emitCall(statement.call, frame)
                is Statement.While -> {
                    val head = Label()
                    val end = Label()
                    bind(head)
                    expression(statement.condition, frame)
                    emit(Opcode.JZ, target = end)
                    frame.block { compileStatements(statement.body, frame, returnLabel) }
                    emit(Opcode.JMP, target = head)
                    bind(end)
                }
                is Statement.Return -> {
                    expression(statement.returnValue, frame)
                    emit(Opcode.JMP, target = returnLabel)
                }
            }
        }
        currentSource = enclosingSource
    }

    private fun expression(value: Expression, frame: Frame) {
        when (value) {
            is Expression.Number -> loadNumber(value.value)
            is Expression.StringLiteral -> {
                val bytes = value.bytes()
                emit(Opcode.LDI, target = staticData(word(bytes.size) + bytes))
            }
            is Expression.Variable -> {
                val buffer = buffers[value.name]
                if (buffer != null && !frame.contains(value.name)) {
                    emit(Opcode.LDI, target = buffer)
                } else {
                    emit(Opcode.LDF, frame.offset(value.name))
                }
            }
            is Expression.Binary -> binary(value, frame)
            is Expression.Call -> emitCall(value, frame)
        }
    }

    private fun emitCall(call: Expression.Call, frame: Frame) {
        val builtin = when (call.name) {
            "put_byte" -> Opcode.ST
            "load_byte" -> Opcode.LDB
            "load_word" -> Opcode.LDW
            else -> null
        }
        if (builtin != null) {
            expression(call.arguments.single(), frame)
            emit(builtin, if (builtin == Opcode.ST) layout.outputPort else 0)
            return
        }

        val frameOffset = call.arguments.size * WORD_BYTES

        if (!call.arguments.isEmpty()) {
            val indexToOffset = mutableMapOf<Int, Int>()
            call.arguments.forEachIndexed { index, expression ->
                expression(expression, frame)
                val offset = frame.allocate()
                emit(Opcode.STF, offset)
                indexToOffset[index] = offset
            }

            emit(Opcode.ADJSP, -frameOffset)

            call.arguments.forEachIndexed { index, _ ->
                emit(Opcode.LDF, frameOffset + indexToOffset[index]!!)
                emit(Opcode.STF, index * WORD_BYTES)
            }
        }

        val target = requireNotNull(functions[call.name]) {
            "Unknown procedure: ${call.name}"
        }
        emit(Opcode.CALL, target = target)
        emit(Opcode.ADJSP, frameOffset)
    }

    private fun loadNumber(value: Int) {
        if (value in -0x800000..0x7fffff) {
            emit(Opcode.LDI, value)
        } else {
            emit(Opcode.LDI, target = staticData(word(value)))
            emit(Opcode.LDW)
        }
    }

    private fun binary(value: Expression.Binary, frame: Frame) {
        expression(value.left, frame)
        val immediate = immediateAddend(value)
        if (immediate != null) {
            emit(Opcode.ADDI, immediate)
        } else {
            val left = frame.allocate()
            emit(Opcode.STF, left)
            expression(value.right, frame)
            when (value.operator) {
                "+" -> emit(Opcode.ADDF, left)
                "*" -> emit(Opcode.MULF, left)
                "==", "!=" -> emit(Opcode.SUBF, left)
                "-" -> {
                    val right = frame.allocate()
                    emit(Opcode.STF, right)
                    emit(Opcode.LDF, left)
                    emit(Opcode.SUBF, right)
                }
                else -> error("Unknown operator: ${value.operator}")
            }
        }
        if (value.operator == "==" || value.operator == "!=") {
            val equal = Label()
            val end = Label()
            emit(Opcode.JZ, target = equal)
            emit(Opcode.LDI, if (value.operator == "!=") 1 else 0)
            emit(Opcode.JMP, target = end)
            bind(equal)
            emit(Opcode.LDI, if (value.operator == "==") 1 else 0)
            bind(end)
        }
    }

    private fun immediateAddend(value: Expression.Binary): Int? {
        val right = (value.right as? Expression.Number)?.value?.toLong() ?: return null
        val addend = when (value.operator) {
            "+" -> right
            "-", "==", "!=" -> -right
            else -> return null
        }
        return if (addend in -0x800000..0x7fffff) addend.toInt() else null
    }

    private fun staticData(bytes: ByteArray): Label = Label().also { data += Data(it, bytes) }

    private fun word(value: Int): ByteArray = ByteBuffer.allocate(WORD_BYTES)
        .order(ByteOrder.LITTLE_ENDIAN)
        .putInt(value)
        .array()

    private fun address(): Int = ENTRY + operations.size * WORD_BYTES

    private fun bind(label: Label) {
        label.address = address()
    }

    private fun emit(opcode: Opcode, argument: Int = 0, target: Label? = null) {
        operations += Operation(opcode, argument, target, currentSource)
    }
}

fun compile(
    source: String,
    layout: MemoryLayout = MemoryLayout.DEFAULT,
    sourceName: String = "<source>",
): Compilation = Compiler(layout, sourceName).compile(Parser(source).parse())

fun main(args: Array<String>) {
    val (layout, positional) = parseMemoryOption(args)

    require(positional.size == 2) {
        "Usage: CompilerKt SOURCE IMAGE [--memory-size=BYTES]"
    }

    val (source, image) = positional
    val result = compile(
        source = Files.readString(Path.of(source)),
        sourceName = Path.of(source).fileName.toString(),
        layout = layout,
    )

    Files.write(Path.of(image), result.image)
    Files.writeString(Path.of("$image.lst"), result.listing)
    Files.writeString(Path.of("$image.ast"), result.ast)
}
