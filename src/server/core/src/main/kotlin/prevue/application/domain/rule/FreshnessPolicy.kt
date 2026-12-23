package prevue.application.domain.rule

import prevue.application.lang.slashed

object FreshnessPolicy {
    inline fun compileOnOpen(mtime: Long, compiled: Long?, builtAt: Long?, classesBuilt: () -> Boolean = { true }): Boolean {
        if (compiled == mtime) return false
        return (builtAt != null && mtime > builtAt) || !classesBuilt()
    }

    fun newerThanBuild(mtime: Long, builtAt: Long?): Boolean = builtAt == null || mtime > builtAt

    // 외부: kotlinc가 선언이 겹친 컴파일을 이 문구들로 보고한다
    private val duplicateErrors = listOf("conflicting overloads", "overload resolution ambiguity", "redeclaration", "conflicting declarations")

    // 외부: kotlinc 는 윈도우에서 경로를 드라이브 글자(C:)부터 적는다
    private val reportedFile = Regex("""^(?:[A-Za-z]:(?=[\\/]))?[^:]*""")

    private fun fileOf(line: String): String = reportedFile.find(line)?.value.orEmpty().slashed()

    private fun names(path: String, file: String): Boolean = path.slashed().let { it == file || it.endsWith("/$file") }

    fun duplicateIn(paths: Collection<String>, messages: String): Boolean =
        messages.lineSequence().filter { ": error:" in it }.any { line ->
            val file = fileOf(line)
            val text = line.substringAfter(": error:").trim().lowercase()
            paths.any { names(it, file) } && duplicateErrors.any(text::startsWith)
        }

    fun blamed(paths: Collection<String>, messages: String): Set<String> {
        val at = messages.lineSequence().filter { ": error:" in it }.map(::fileOf).filter { it.isNotBlank() }.toSet()
        return paths.filter { p -> at.any { names(p, it) } }.toSet()
    }
}
