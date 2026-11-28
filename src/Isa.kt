enum class Opcode(val code: Int, val operand: Operand = Operand.NONE) {
    HALT(0x00),
    LDI(0x01, Operand.SIGNED),
    LDW(0x02),
    LDB(0x03),
    ST(0x04, Operand.ADDRESS),
    LDF(0x05, Operand.FRAME),
    STF(0x06, Operand.FRAME),
    ADDI(0x07, Operand.SIGNED),
    ADDF(0x08, Operand.FRAME),
    SUBF(0x09, Operand.FRAME),
    MULF(0x0a, Operand.FRAME),
    JMP(0x0b, Operand.ADDRESS),
    JZ(0x0c, Operand.ADDRESS),
    CALL(0x0d, Operand.ADDRESS),
    RET(0x0e),
    ADJSP(0x0f, Operand.SIGNED),
    IRET(0x10),
    SETAR(0x11),
    STBAR(0x12),
    STWAR(0x13),
    ;

    companion object {
        val byCode: Map<Int, Opcode> = entries.associateBy { it.code }
    }
}

enum class Operand { NONE, SIGNED, ADDRESS, FRAME }

data class Instruction(val opcode: Opcode, val argument: Int = 0) {
    init {
        require(
            when (opcode.operand) {
                Operand.NONE -> argument == 0
                Operand.SIGNED -> argument in -0x800000..0x7fffff
                Operand.ADDRESS, Operand.FRAME -> argument in 0..0xffffff
            },
        ) { "Invalid operand for ${opcode.name}: $argument" }
    }

    fun encode(): Int = opcode.code.shl(24) or (argument and 0xffffff)

    override fun toString(): String = disassemble(MemoryLayout.DEFAULT)

    fun disassemble(layout: MemoryLayout): String = when (opcode.operand) {
        Operand.NONE -> opcode.name
        Operand.SIGNED -> "${opcode.name} $argument"
        Operand.ADDRESS -> "${opcode.name} ${layout.hexAddress(argument)}"
        Operand.FRAME -> "${opcode.name} [SP+$argument]"
    }

    companion object {
        fun decode(word: Int): Instruction {
            val opcode = requireNotNull(Opcode.byCode[word ushr 24]) {
                "Unknown opcode: 0x%02x".format(word ushr 24)
            }
            val argument = if (opcode.operand == Operand.SIGNED) {
                word.shl(8).shr(8)
            } else {
                word and 0xffffff
            }
            return Instruction(opcode, argument)
        }
    }
}

const val WORD_BYTES = 4
const val INPUT_VECTOR = 0
const val ENTRY = INPUT_VECTOR + WORD_BYTES

class MemoryLayout(val ramSize: Int) {
    init {
        // The compiler loads addresses of static data with a signed 24-bit LDI.
        require(ramSize in (ENTRY + WORD_BYTES)..0x800000) {
            "RAM size must be between ${ENTRY + WORD_BYTES} and 8388608 bytes: $ramSize"
        }
    }

    val inputPort = ramSize
    val outputPort = ramSize + WORD_BYTES
    val maxAddressLength = (outputPort + WORD_BYTES - 1).toString(16).length
    private val addressFormat = "0x%0${maxAddressLength}x"

    fun hexAddress(value: Int): String = addressFormat.format(value)

    companion object {
        val DEFAULT = MemoryLayout(0xfff0)
    }
}

fun parseMemoryOption(args: Array<String>): Pair<MemoryLayout, List<String>> {
    val (options, positional) = args.partition { it.startsWith("--memory-size=") }
    require(options.size <= 1) { "Specify --memory-size only once" }

    val size = options.singleOrNull()?.substringAfter('=')
        ?: return MemoryLayout.DEFAULT to positional
    val bytes = if (size.startsWith("0x", ignoreCase = true)) {
        size.drop(2).toIntOrNull(16)
    } else {
        size.toIntOrNull()
    }
    val ramSize = requireNotNull(bytes) { "Invalid RAM size: $size" }
    return MemoryLayout(ramSize) to positional
}
