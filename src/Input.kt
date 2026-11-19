import java.nio.file.Files
import java.nio.file.Path

data class InputEvent(val tick: Int, val byte: Int) {
    init {
        require(tick > 0 && byte in 0..255) { "Expected a positive tick and a byte (0..255)" }
    }
}

fun readInputSchedule(path: Path): List<InputEvent> = Files.readAllLines(path)
    .mapIndexedNotNull { index, line ->
        val content = line.substringBefore('#').trim()
        if (content.isEmpty()) return@mapIndexedNotNull null
        val fields = content.split(Regex("\\s+"))
        require(fields.size == 2) { "$path:${index + 1}: expected TICK BYTE" }
        val tick = fields[0].toIntOrNull()
        val raw = fields[1]
        val byte = if (raw.startsWith("0x", ignoreCase = true)) {
            raw.drop(2).toIntOrNull(16)
        } else {
            raw.toIntOrNull()
        }
        require(tick != null && tick > 0 && byte != null && byte in 0..255) {
            "$path:${index + 1}: expected a positive tick and a byte (0..255)"
        }
        InputEvent(tick, byte)
    }

class InputDevice(events: List<InputEvent>) {
    private val schedule = events.toList()
    private var nextEvent = 0
    private val buffer = ArrayDeque<Int>(CAPACITY)
    val pending: Boolean
        get() = buffer.isNotEmpty()

    init {
        for (i in 1 until schedule.size) {
            require(schedule[i].tick >= schedule[i - 1].tick) { "Input ticks must be nondecreasing" }
        }
    }

    fun arrive(tick: Int): String = buildString {
        while (nextEvent < schedule.size && schedule[nextEvent].tick == tick) {
            val byte = schedule[nextEvent++].byte
            if (buffer.size == CAPACITY) {
                append(" overrun=0x%02x".format(byte))
            } else {
                buffer.addLast(byte)
                append(" arrival=0x%02x".format(byte))
            }
        }
    }

    fun read(): Int = checkNotNull(buffer.removeFirstOrNull()) { "Input port is empty" }

    private companion object {
        const val CAPACITY = 2
    }
}
