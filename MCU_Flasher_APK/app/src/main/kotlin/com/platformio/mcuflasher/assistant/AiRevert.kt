package com.platformio.mcuflasher.assistant

/** How far a revert goes, as on the desktop's Revert AI edit card. */
internal enum class RevertMode {
    /** Takes this edit's lines back out and keeps everything written after it. */
    ONLY_THIS,
    /** Puts each file this edit or a later one touched back as it was before this edit. */
    GO_BACK,
}

/** One file of a revert: the text it gets, or null when nothing is written, and what happens to it in words. */
internal data class PlannedFile(val name: String, val text: String?, val note: String)

/** What a revert would do, worked out before anything is written. */
internal data class RevertPlan(val mode: RevertMode, val editIds: List<String>, val files: List<PlannedFile>) {
    val writes: List<PlannedFile> get() = files.filter { it.text != null }
}

/** One edit's text taken back out of a file: the new text, how many changes went and how many had to stay. */
internal data class Undone(val text: String, val undone: Int, val blocked: Int)

/** A line of an edit's diff for the preview: removed ('-'), changed ('~'), added ('+'), or a gap between changes. */
internal data class DiffRow(val kind: Char, val text: String)

/** A ported, line-based version of the desktop's ai_revert: undo one edit, or go back to before it. */
internal object AiRevert {
    /** Lines between the common head and tail worth comparing; past this a revert can only go back whole. */
    private const val MAX_CELLS = 1_500_000L

    private class Op(val equal: Boolean, val i1: Int, val i2: Int, val j1: Int, val j2: Int)

    /**
     * Works out a revert of edit [chosen] (from [edits], newest first) against the editor's current text, [current]
     * by tab name. Files the AI made stay: deleting a tab is left to the user.
     */
    fun plan(edits: List<AiEdit>, chosen: String, mode: RevertMode, current: Map<String, String>): RevertPlan {
        val index = edits.indexOfFirst { it.id == chosen }
        require(index >= 0) { "Not one of the sketch's AI edits." }
        val edit = edits[index]
        return when (mode) {
            RevertMode.ONLY_THIS -> RevertPlan(mode, listOf(edit.id), edit.changes.map { change ->
                val now = current[change.file]
                when {
                    now == null -> PlannedFile(change.file, null, "is no longer a tab, so nothing changes there.")
                    change.before == null -> PlannedFile(change.file, null, "was made by the AI and stays; delete it from Files if you do not need it.")
                    now == change.before -> PlannedFile(change.file, null, "is already as it was before this edit.")
                    else -> {
                        val undone = undoChange(now, change.before, change.after)
                        when {
                            undone.undone == 0 -> PlannedFile(change.file, null, "was changed again since, so this edit's lines stay.")
                            undone.blocked > 0 -> PlannedFile(
                                change.file, undone.text,
                                "${undone.undone} of ${undone.undone + undone.blocked} changes come out; the rest were changed again since and stay.",
                            )
                            else -> PlannedFile(change.file, undone.text, "goes back to how it was before this edit; later changes elsewhere stay.")
                        }
                    }
                }
            })
            RevertMode.GO_BACK -> {
                // Oldest first, so each file goes back to its text before the first edit at or after this point.
                val affected = edits.subList(0, index + 1).asReversed()
                val targets = LinkedHashMap<String, String?>()
                for (step in affected) for (change in step.changes) if (change.file !in targets) targets[change.file] = change.before
                RevertPlan(mode, affected.map { it.id }, targets.map { (name, before) ->
                    val now = current[name]
                    when {
                        now == null -> PlannedFile(name, null, "is no longer a tab, so nothing changes there.")
                        before == null -> PlannedFile(name, null, "was made by the AI and stays; delete it from Files if you do not need it.")
                        now == before -> PlannedFile(name, null, "is already as it was then.")
                        else -> PlannedFile(name, before, "goes back to how it was before this edit, later changes included.")
                    }
                })
            }
        }
    }

    /**
     * The edit [before]→[after] taken out of [current]. Later changes elsewhere stay; a change whose lines were edited
     * again since is blocked and left alone.
     */
    fun undoChange(current: String, before: String, after: String): Undone {
        val base = lines(newlinesLike(after, current))
        val ours = lines(current)
        val theirs = lines(newlinesLike(before, current))
        val wanted = opcodes(base, theirs)
        val survived = opcodes(base, ours)
        if (wanted == null || survived == null) {
            return if (current == newlinesLike(after, current)) Undone(newlinesLike(before, current), 1, 0) else Undone(current, 0, 1)
        }
        val position = HashMap<Int, Int>()
        for (op in survived) if (op.equal) for (k in op.i1 until op.i2) position[k] = op.j1 + k - op.i1
        val result = ours.toMutableList()
        var undone = 0
        var blocked = 0
        for (op in wanted.asReversed()) {
            if (op.equal) continue
            val original = theirs.subList(op.j1, op.j2)
            val previous: Int? = if (op.i1 > 0) position[op.i1 - 1] else -1
            val following: Int? = if (op.i2 < base.size) position[op.i2] else ours.size
            val places = (op.i1 until op.i2).map { position[it] }
            val consecutive = places.isEmpty() || (places.none { it == null } && places.indices.all { places[it] == places[0]!! + it })
            val located = places.none { it == null } && consecutive &&
                (places.isNotEmpty() || (previous != null && following == previous + 1))
            if (located) {
                val start = if (places.isNotEmpty()) places[0]!! else following!!
                val span = result.subList(start, start + places.size)
                span.clear()
                span.addAll(original)
            } else if (previous == null || following == null ||
                (if (following > previous + 1) ours.subList(previous + 1, following) else emptyList()) != original) {
                blocked++
                continue
            }
            undone++
        }
        return Undone(result.joinToString(""), undone, blocked)
    }

    /** The removed and added lines of [before]→[after], with a gap row between changes; at most [limit] rows. */
    fun diff(before: String, after: String, limit: Int = 200): List<DiffRow> {
        val a = lines(before)
        val b = lines(after)
        val ops = opcodes(a, b) ?: return listOf(DiffRow(' ', "Too large to compare line by line."))
        val rows = ArrayList<DiffRow>()
        for (op in ops) {
            if (op.equal) continue
            if (rows.isNotEmpty()) rows += DiffRow('⋯', "")
            for (k in op.i1 until op.i2) rows += DiffRow('-', a[k].trimEnd('\n', '\r'))
            // Lines that take the place of removed ones are changed ('~'); any beyond them are added ('+').
            val replaced = op.i2 - op.i1
            for (k in op.j1 until op.j2) rows += DiffRow(if (k - op.j1 < replaced) '~' else '+', b[k].trimEnd('\n', '\r'))
            if (rows.size >= limit) return rows.take(limit) + DiffRow('⋯', "More changes not shown.")
        }
        return rows
    }

    /** Lines removed and added by [before]→[after], or null when too large to compare. */
    fun counts(before: String?, after: String): Pair<Int, Int>? {
        val a = lines(before.orEmpty())
        val b = lines(after)
        val ops = opcodes(a, b) ?: return null
        return ops.filterNot { it.equal }.sumOf { it.i2 - it.i1 } to ops.filterNot { it.equal }.sumOf { it.j2 - it.j1 }
    }

    /** Lines with their endings kept, so joining them gives the text back. */
    internal fun lines(text: String): List<String> {
        val out = ArrayList<String>()
        var start = 0
        for (k in text.indices) {
            if (text[k] == '\n') {
                out += text.substring(start, k + 1)
                start = k + 1
            }
        }
        if (start < text.length) out += text.substring(start)
        return out
    }

    /** Gives a recorded text the line endings the file uses now. */
    private fun newlinesLike(text: String, sample: String): String {
        val windows = "\r\n" in sample
        if (windows == ("\r\n" in text) || '\n' !in sample || '\n' !in text) return text
        val plain = text.replace("\r\n", "\n")
        return if (windows) plain.replace("\n", "\r\n") else plain
    }

    /** Equal and changed runs of [a] against [b], with the common head and tail trimmed first; null when too large. */
    private fun opcodes(a: List<String>, b: List<String>): List<Op>? {
        var head = 0
        val limit = minOf(a.size, b.size)
        while (head < limit && a[head] == b[head]) head++
        var endA = a.size
        var endB = b.size
        while (endA > head && endB > head && a[endA - 1] == b[endB - 1]) {
            endA--
            endB--
        }
        val n = endA - head
        val m = endB - head
        if (n.toLong() * m > MAX_CELLS) return null
        val ops = ArrayList<Op>()
        if (head > 0) ops += Op(true, 0, head, 0, head)
        // Longest common subsequence of the middle, filled from the end.
        val width = m + 1
        val table = IntArray((n + 1) * width)
        for (i in n - 1 downTo 0) {
            for (j in m - 1 downTo 0) {
                table[i * width + j] = if (a[head + i] == b[head + j]) table[(i + 1) * width + j + 1] + 1
                else maxOf(table[(i + 1) * width + j], table[i * width + j + 1])
            }
        }
        var i = 0
        var j = 0
        var startI = 0
        var startJ = 0
        while (i < n && j < m) {
            if (a[head + i] == b[head + j]) {
                if (i > startI || j > startJ) ops += Op(false, head + startI, head + i, head + startJ, head + j)
                val fromI = i
                val fromJ = j
                while (i < n && j < m && a[head + i] == b[head + j]) {
                    i++
                    j++
                }
                ops += Op(true, head + fromI, head + i, head + fromJ, head + j)
                startI = i
                startJ = j
            } else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) i++ else j++
        }
        if (n > startI || m > startJ) ops += Op(false, head + startI, head + n, head + startJ, head + m)
        if (endA < a.size) ops += Op(true, endA, a.size, endB, b.size)
        return ops
    }
}
