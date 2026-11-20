data class Program(
    val functions: List<Function>,
    val body: List<Statement>,
    val inputHandler: InputHandler? = null,
) {
    fun tree(): String = buildString {
        appendLine("program")
        for (function in functions) {
            appendTreeLine(1, "fn ${function.name}(${function.parameter})")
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

data class InputHandler(val parameter: String, val body: List<Statement>)

data class Function(
    val name: String,
    val parameter: String,
    val body: List<Statement>,
)

sealed interface Statement {
    data class Let(val name: String, val value: Expression) : Statement
    data class Assign(val name: String, val value: Expression) : Statement
    data class While(
        val condition: Expression,
        val body: List<Statement>,
    ) : Statement
    data class Invoke(val call: Expression.Call) : Statement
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
    data class Call(val name: String, val argument: Expression) : Expression
}

private const val TREE_INDENT = "  "

private fun StringBuilder.appendTreeLine(depth: Int, text: String) {
    append(TREE_INDENT.repeat(depth))
    appendLine(text)
}

private fun StringBuilder.appendTree(statements: List<Statement>, depth: Int) {
    for (statement in statements) {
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
            is Statement.While -> {
                appendTreeLine(depth, "while ${statement.condition.tree()}")
                appendTree(statement.body, depth + 1)
            }
        }
    }
}

private fun Expression.tree(): String = when (this) {
    is Expression.Number -> value.toString()
    is Expression.StringLiteral -> spelling
    is Expression.Variable -> name
    is Expression.Binary -> "($operator ${left.tree()} ${right.tree()})"
    is Expression.Call -> "$name(${argument.tree()})"
}

private val RESERVED_KEYWORDS = setOf("fn", "let", "while")

class Parser(private val source: String) {
    private val token = Regex(
        """\s+|//[^\r\n]*|0[xX][0-9a-fA-F]+|[0-9]+|[A-Za-z_][A-Za-z_0-9]*|""" +
            """"(?:[^"\\\r\n]|\\[nrt0"\\])*"|[@{}();=+*\-]""",
    )
    private val identifier = Regex("[A-Za-z_][A-Za-z_0-9]*")
    private var offset = 0
    private var current = readToken()

    fun parse(): Program {
        val functions = mutableListOf<Function>()
        var inputHandler: InputHandler? = null
        while (current == "fn" || current == "@") {
            if (accept("fn")) {
                functions += Function(name(), parameter(), block())
            } else {
                expect("@")
                expect("input")
                require(inputHandler == null) { "Duplicate input interrupt handler" }
                inputHandler = InputHandler(parameter(), block())
            }
        }
        val body = buildList {
            while (current != null) add(statement())
        }
        return Program(functions, body, inputHandler)
    }

    private fun parameter(): String {
        expect("(")
        val parameter = name()
        expect(")")
        return parameter
    }

    private fun block(): List<Statement> {
        expect("{")
        return buildList {
            while (!accept("}")) add(statement())
        }
    }

    private fun statement(): Statement {
        if (accept("while")) {
            expect("(")
            val condition = expression()
            expect(")")
            return Statement.While(condition, block())
        }
        val declaration = accept("let")
        val name = name()
        val statement = when {
            declaration -> {
                expect("=")
                Statement.Let(name, expression())
            }
            accept("=") -> Statement.Assign(name, expression())
            else -> Statement.Invoke(call(name))
        }
        expect(";")
        return statement
    }

    private fun expression(): Expression = binary(::product, setOf("+", "-"))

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
        expect("(")
        val argument = expression()
        expect(")")
        return Expression.Call(name, argument)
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
                return value
            }
        }
        return null
    }
}
