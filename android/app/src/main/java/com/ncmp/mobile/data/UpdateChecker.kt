package com.ncmp.mobile.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.net.URLEncoder

/** 新版本信息：版本号（如 v1.2.8）与下载页（已套国内镜像入口）。 */
data class UpdateInfo(val version: String, val url: String)

/**
 * 检查结果。
 *
 * [reachable] 为 false 表示**没连上**（网络不通 / 被限流 / 两个通道都失败），
 * 这和「连上了但已是最新版」是两回事，调用方必须分开处理：
 * 只有前者不该写检查时间戳，否则一次抖动会白白锁死 24 小时。
 */
data class UpdateCheckResult(val reachable: Boolean, val info: UpdateInfo?)

/**
 * 启动时查一次 GitHub Releases。只提示、只打开下载页，不下载也不安装。
 *
 * 与桌面端 app/update_check.py 用同一个接口、同一套版本号比较规则。
 *
 * 两条通道：
 * 1. api.github.com 返回 JSON，信息最全；
 * 2. api 走不通时回退到 github.com/.../releases/latest，靠 302 跳转后的
 *    最终地址取出 tag —— 不需要解析 HTML，国内多数情况下比 API 更容易通。
 */
object UpdateChecker {
    private const val API_LATEST_RELEASE =
        "https://api.github.com/repos/longyanbo1224-debug/ncmp_desktop/releases/latest"
    private const val WEB_LATEST_RELEASE =
        "https://github.com/longyanbo1224-debug/ncmp_desktop/releases/latest"
    private const val RELEASES_URL =
        "https://github.com/longyanbo1224-debug/ncmp_desktop/releases"

    /** GitHub 国内镜像代理；给用户点的下载页都套它，github.com 国内常常打不开。 */
    private const val MIRROR_PROXY = "https://github.akams.cn/?url="
    private val client = OkHttpClient()

    /** 把 github.com 地址套上镜像入口（整串百分号编码，跟镜像的格式一致）。 */
    private fun mirror(url: String): String =
        MIRROR_PROXY + URLEncoder.encode(url, "UTF-8")

    suspend fun check(current: String): UpdateCheckResult = withContext(Dispatchers.IO) {
        fetchFromApi(current)?.let { return@withContext it }
        fetchFromWebRedirect(current)?.let { return@withContext it }
        UpdateCheckResult(reachable = false, info = null)
    }

    /** 通道 1：GitHub API（JSON）。连上就算 reachable，哪怕已是最新版。 */
    private fun fetchFromApi(current: String): UpdateCheckResult? = try {
        val request = Request.Builder()
            .url(API_LATEST_RELEASE)
            .header("Accept", "application/vnd.github+json")
            .header("User-Agent", "ncmp-mobile")
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return@use null
            val data = JSONObject(response.body?.string().orEmpty())
            val tag = data.optString("tag_name").trim()
            if (tag.isEmpty()) return@use null
            val url = data.optString("html_url").ifBlank { RELEASES_URL }
            UpdateCheckResult(
                reachable = true,
                info = if (isNewer(tag, current)) UpdateInfo(tag, mirror(url)) else null,
            )
        }
    } catch (_: Exception) {
        null
    }

    /**
     * 通道 2：releases/latest 的 302 跳转。
     *
     * github.com 会把 /releases/latest 重定向到 /releases/tag/vX.Y.Z，
     * 跟着跳转后读最终地址的最后一段就是 tag，省掉解析 HTML。
     */
    private fun fetchFromWebRedirect(current: String): UpdateCheckResult? = try {
        val request = Request.Builder()
            .url(WEB_LATEST_RELEASE)
            .header("User-Agent", "ncmp-mobile")
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return@use null
            val finalUrl = response.request.url.toString()
            val tag = finalUrl.substringAfterLast('/').trim()
            // 没跳转（停在 /latest）或跳到别处时，取不到像样的 tag，视为此路不通
            if (tag.isEmpty() || tag.equals("latest", ignoreCase = true)) return@use null
            if (!tag.startsWith("v", ignoreCase = true)) return@use null
            UpdateCheckResult(
                reachable = true,
                info = if (isNewer(tag, current))
                    UpdateInfo(tag, mirror("$RELEASES_URL/tag/$tag")) else null,
            )
        }
    } catch (_: Exception) {
        null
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
