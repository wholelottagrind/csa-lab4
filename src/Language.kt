data class Program(
    val functions: List<Function>,
    val body: List<LocatedStatement>,
    val inputHandler: InputHandler? = null,
    val buffers: List<BufferDeclaration> = emptyList(),
) {
    fun tree(): String = buildString {
        appendLine("program")
        for (buffer in buffers) appendTreeLine(1, "buffer ${buffer.name}[${buffer.size}]")
        for (function in functions) {
            appendTreeLine(1, "fn ${function.name}(${function.parameters.joinToString(", ")})")
            appendTree(function.body, 2)
        }
        inputHandler?.let { handler ->
            appendTreeLine(1, "@input(${handler.parameter})")
            appendTree(handler.body, 2)
        }
        appendTreeLine(1, "main")
        appendTree(body, 2)
    }
}

data class SourceFragment(val line: Int, val column: Int, val text: String)
data class LocatedStatement(val statement: Statement, val source: SourceFragment)

data class InputHandler(
    val parameter: String,
    val header: SourceFragment,
    val body: List<LocatedStatement>,
)
data class BufferDeclaration(val name: String, val size: Int)

data class Function(
    val name: String,
    val parameters: List<String>,
    val header: SourceFragment,
    val body: List<LocatedStatement>,
)

sealed interface Statement {
    data class Let(val name: String, val value: Expression) : Statement
    data class Assign(val name: String, val value: Expression) : Statement
    data class While(
        val condition: Expression,
        val body: List<LocatedStatement>,
    ) : Statement
    data class Invoke(val call: Expression.Call) : Statement
    data class Store(val byte: Boolean, val address: Expression, val value: Expression) : Statement
    data class If(
        val condition: Expression,
        val thenBody: List<LocatedStatement>,
        val elseBody: List<LocatedStatement>,
    ) : Statement
    data class Return(val returnValue: Expression) : Statement
}

sealed interface Expression {
    data class Number(val value: Int) : Expression
    data class StringLiteral(val spelling: String) : Expression {
        fun bytes(): ByteArray = buildString {
            var index = 1
            while (index < spelling.lastIndex) {
                val char = spelling[index++]
                append(
                    if (char != '\\') {
                        char
                    } else {
                        when (val escaped = spelling[index++]) {
                            'n' -> '\n'
                            'r' -> '\r'
                            't' -> '\t'
                            '0' -> '\u0000'
                            else -> escaped
                        }
                    },
                )
            }
        }.encodeToByteArray()
    }

    data class Variable(val name: String) : Expression
    data class Binary(
        val left: Expression,
        val operator: String,
        val right: Expression,
    ) : Expression
    data class Call(val name: String, val arguments: List<Expression>) : Expression
}

private const val TREE_INDENT = "  "

private fun StringBuilder.appendTreeLine(depth: Int, text: String) {
    append(TREE_INDENT.repeat(depth))
    appendLine(text)
}

private fun StringBuilder.appendTree(statements: List<LocatedStatement>, depth: Int) {
    for ((statement) in statements) {
        when (statement) {
            is Statement.Let -> appendTreeLine(
                depth,
                "let ${statement.name} = ${statement.value.tree()}",
            )
            is Statement.Assign -> appendTreeLine(
                depth,
                "set ${statement.name} = ${statement.value.tree()}",
            )
            is Statement.Invoke -> appendTreeLine(depth, statement.call.tree())
            is Statement.Store -> {
                val op = if (statement.byte) "store_byte" else "store_word"
                appendTreeLine(depth, "$op(${statement.address.tree()}, ${statement.value.tree()})")
            }
            is Statement.If -> {
                appendTreeLine(depth, "if ${statement.condition.tree()}")
                appendTree(statement.thenBody, depth + 1)
                if (statement.elseBody.isNotEmpty()) {
                    appendTreeLine(depth, "else")
                    appendTree(statement.elseBody, depth + 1)
                }
            }
            is Statement.While -> {
                appendTreeLine(depth, "while ${statement.condition.tree()}")
                appendTree(statement.body, depth + 1)
            }
            is Statement.Return -> {
                appendTreeLine(depth, "return ${statement.returnValue.tree()}")
            }
        }
    }
}

private fun Expression.tree(): String = when (this) {
    is Expression.Number -> value.toString()
    is Expression.StringLiteral -> spelling
    is Expression.Variable -> name
    is Expression.Binary -> "($operator ${left.tree()} ${right.tree()})"
    is Expression.Call -> "$name(${arguments.joinToString(", ") { it.tree() }})"
}

private val RESERVED_KEYWORDS = setOf("fn", "let", "while", "if", "else", "buffer")

class Parser(source: String) {
    private val source = source.replace("\r\n", "\n").replace('\r', '\n')
    private val lineStarts = buildList {
        add(0)
        this@Parser.source.forEachIndexed { index, char -> if (char == '\n') add(index + 1) }
    }

    private val token = Regex(
        """\s+|//[^\r\n]*|0[xX][0-9a-fA-F]+|[0-9]+|[A-Za-z_][A-Za-z_0-9]*|""" +
            """"(?:[^"\\\r\n]|\\[nrt0"\\])*"|==|!=|[@{}();,=+*\[\]\-]""",
    )
    private val identifier = Regex("[A-Za-z_][A-Za-z_0-9]*")
    private var offset = 0
    private var tokenStart = 0
    private var previousEnd = 0
    private var current = readToken()

    private fun fragment(start: Int): SourceFragment {
        val index = lineStarts.binarySearch(start)
        val line = if (index >= 0) {
            index
        } else {
            val insertionPoint = -(index + 1)
            insertionPoint - 1
        }
        return SourceFragment(line + 1, start - lineStarts[line] + 1, source.substring(start, previousEnd))
    }

    fun parse(): Program {
        val functions = mutableListOf<Function>()
        val buffers = mutableListOf<BufferDeclaration>()
        var inputHandler: InputHandler? = null
        while (current in setOf("fn", "@", "buffer")) {
            val start = tokenStart
            if (accept("fn")) {
                val name = name()

                expect("(")
                val params = mutableListOf<String>()
                while (current != ")") {
                    params.add(name())
                    accept(",")
                }
                expect(")")

                functions += Function(name, params, fragment(start), block())
            } else if (accept("buffer")) {
                val name = name()
                expect("[")
                val size = current?.toIntOrNull()
                require(size != null && size > 0) { "Expected positive buffer size in bytes" }
                advance()
                expect("]")
                expect(";")
                buffers += BufferDeclaration(name, size)
            } else {
                expect("@")
                expect("input")
                require(inputHandler == null) { "Duplicate input interrupt handler" }
                val parameter = parameter()
                inputHandler = InputHandler(parameter, fragment(start), block())
            }
        }
        val body = buildList {
            while (current != null) add(statement())
        }
        return Program(functions, body, inputHandler, buffers)
    }

    private fun parameter(): String {
        expect("(")
        val parameter = name()
        expect(")")
        return parameter
    }

    private fun block(): List<LocatedStatement> {
        expect("{")
        return buildList {
            while (!accept("}")) add(statement())
        }
    }

    private fun statement(): LocatedStatement {
        val start = tokenStart
        if (accept("if")) {
            expect("(")
            val condition = expression()
            expect(")")
            val header = fragment(start)
            val thenBody = block()
            val elseBody = if (accept("else")) block() else emptyList()
            return LocatedStatement(Statement.If(condition, thenBody, elseBody), header)
        }
        if (accept("while")) {
            expect("(")
            val condition = expression()
            expect(")")
            val header = fragment(start)
            return LocatedStatement(Statement.While(condition, block()), header)
        }
        if (accept("return")) {
            val returnValue = expression()
            expect(";")
            val header = fragment(start)
            return LocatedStatement(Statement.Return(returnValue), header)
        }
        val declaration = accept("let")
        val name = name()
        val statement = when {
            declaration -> {
                expect("=")
                Statement.Let(name, expression())
            }
            accept("=") -> Statement.Assign(name, expression())
            name == "store_word" || name == "store_byte" -> {
                expect("(")
                val address = expression()
                expect(",")
                val value = expression()
                expect(")")
                Statement.Store(name == "store_byte", address, value)
            }
            else -> Statement.Invoke(call(name))
        }
        expect(";")
        return LocatedStatement(statement, fragment(start))
    }

    private fun expression(): Expression = binary(::sum, setOf("==", "!="))

    private fun sum(): Expression = binary(::product, setOf("+", "-"))

    private fun product(): Expression = binary(::primary, setOf("*"))

    private fun binary(
        operand: () -> Expression,
        operators: Set<String>,
    ): Expression {
        var left = operand()
        while (true) {
            val operator = current ?: return left
            if (operator !in operators) return left
            advance()
            left = Expression.Binary(left, operator, operand())
        }
    }

    private fun primary(): Expression {
        if (accept("(")) {
            val value = expression()
            expect(")")
            return value
        }
        val value = current ?: error("Expected expression at end of source")
        if (value.first().isDigit() || value.startsWith('"')) {
            advance()
            return when {
                value.startsWith('"') -> Expression.StringLiteral(value)
                value.startsWith("0x", ignoreCase = true) ->
                    Expression.Number(value.drop(2).toUInt(16).toInt())
                else -> Expression.Number(value.toInt())
            }
        }
        val name = name()
        return if (current == "(") call(name) else Expression.Variable(name)
    }

    private fun call(name: String): Expression.Call {
        val arguments = mutableListOf<Expression>()

        expect("(")
        while (!accept(")")) {
            arguments.add(expression())
            accept(",")
        }

        return Expression.Call(name, arguments)
    }

    private fun name(): String {
        val value = current
        require(
            value != null && identifier.matches(value) &&
                value !in RESERVED_KEYWORDS,
        ) {
            "Expected identifier, got ${value ?: "end of source"}"
        }
        advance()
        return value
    }

    private fun expect(expected: String) {
        require(accept(expected)) {
            "Expected '$expected', got ${current ?: "end of source"}"
        }
    }

    private fun accept(expected: String): Boolean {
        if (current != expected) return false
        advance()
        return true
    }

    private fun advance() {
        previousEnd = offset
        current = readToken()
    }

    private fun readToken(): String? {
        while (offset < source.length) {
            val match = requireNotNull(token.matchAt(source, offset)) {
                "Unexpected character at offset $offset"
            }
            offset += match.value.length
            val value = match.value
            if (!value.first().isWhitespace() && !value.startsWith("//")) {
                tokenStart = match.range.first
                return value
            }
        }
        return null
    }
}
