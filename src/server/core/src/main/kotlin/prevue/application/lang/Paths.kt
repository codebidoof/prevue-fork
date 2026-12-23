package prevue.application.lang

private val separator = System.getProperty("file.separator").single()

fun String.slashed(): String = replace(separator, '/')
