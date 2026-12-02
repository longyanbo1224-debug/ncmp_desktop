package com.ncmp.mobile.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject

/** 新版本信息：版本号（如 v1.2.8）与下载页。 */
data class UpdateInfo(val version: String, val url: String)

/**
 * 启动时查一次 GitHub Releases。只提示、只打开下载页，不下载也不安装。
 *
 * 与桌面端 app/update_check.py 用同一个接口、同一套版本号比较规则。
 */
object UpdateChecker {
    private const val API_LATEST_RELEASE =
        "https://api.github.com/repos/longyanbo1224-debug/ncmp_desktop/releases/latest"
    private const val RELEASES_URL =
        "https://github.com/longyanbo1224-debug/ncmp_desktop/releases/latest"
    private val client = OkHttpClient()

    suspend fun check(current: String): UpdateInfo? = withContext(Dispatchers.IO) {
        try {
            val request = Request.Builder()
                .url(API_LATEST_RELEASE)
                .header("Accept", "application/vnd.github+json")
                .header("User-Agent", "ncmp-mobile")
                .build()
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return@withContext null
                val data = JSONObject(response.body?.string().orEmpty())
                val tag = data.optString("tag_name").trim()
                if (!isNewer(tag, current)) return@withContext null
                val url = data.optString("html_url").ifBlank { RELEASES_URL }
                UpdateInfo(tag, url)
            }
        } catch (_: Exception) {
            null
        }
    }

    /** 与 app/version.py 的 is_newer 一致：只比数字段，短的补 0。 */
    fun isNewer(candidate: String, current: String): Boolean {
        val a = parseVersion(candidate)
        val b = parseVersion(current)
        if (a.isEmpty() || b.isEmpty()) return false
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }
            val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    private fun parseVersion(text: String): List<Int> {
        val parts = mutableListOf<Int>()
        for (chunk in text.trim().removePrefix("v").removePrefix("V").split(".")) {
            var digits = ""
            for (c in chunk) {
                if (c.isDigit()) digits += c else break
            }
            if (digits.isEmpty()) break
            val value = digits.toIntOrNull() ?: break
            parts += value
        }
        return parts
    }
}
