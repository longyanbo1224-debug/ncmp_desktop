package com.ncmp.mobile.data

import org.json.JSONArray
import org.json.JSONObject

/**
 * 服务端任务数据有问题：说明不清就停下，绝不带病提交。
 *
 * 评分是写操作，提交错了会永久留在账号上，所以验货独立成一层，
 * 在任何评分请求发出之前就把不合格的数据整单拒收。
 */
class TaskDataException(message: String) : RuntimeException(message)

/**
 * 提交结果不明：既不能当成功，也不能当失败。
 *
 * 超时 / 断连 / 响应不是 JSON 时，服务端可能已经记下这次评分。抛这个异常
 * 就是要求上层**立刻中止本轮**，绝不能接着评下一首。
 */
class UncertainSubmission(message: String) : RuntimeException(message)

/** 任务数据验货（对应桌面端 core/validators/rows.py）。 */
object RowValidator {
    private val INVALID_IDS = setOf("", "none", "null", "undefined")

    /** id / resourceId 是否可用：null、空串、字面量 "null" 都不算。 */
    fun validId(value: Any?): Boolean {
        if (value == null || value === JSONObject.NULL) return false
        if (value is Boolean) return false
        return value.toString().trim().lowercase() !in INVALID_IDS
    }

    private fun fail(what: String): Nothing = throw TaskDataException(
        "服务端返回的任务数据有问题：$what。为避免评错或重复评分，今天先不提交任何评分。",
    )

    private fun text(obj: JSONObject, key: String): String {
        val value = obj.opt(key)
        return if (value == null || value === JSONObject.NULL) "" else value.toString().trim()
    }

    /**
     * 逐行验货。任一行不合格就整单拒收（零评分请求），不做「跳过这一行继续跑」——
     * 数据说不清时跳着跑等于绕过校验去提交。
     *
     * @param extra 额外清单：未完成的行还必须有 resourceId（听歌上报要用）。
     */
    fun checkedRows(rows: Any?, extra: Boolean): List<JSONObject> {
        if (rows !is JSONArray) fail(if (extra) "额外任务清单不是数组" else "每日任务数据缺少作品清单")
        val out = mutableListOf<JSONObject>()
        val seenIds = mutableSetOf<String>()
        for (i in 0 until rows.length()) {
            val label = if (extra) "第 ${i + 1} 条额外任务" else "第 ${i + 1} 条任务"
            val row = rows.opt(i)
            if (row !is JSONObject) fail("$label 不是对象")
            val work = row.opt("work")
            if (work !is JSONObject) fail("$label 缺少作品信息")
            if (!validId(work.opt("id"))) fail("$label 的作品缺少 id")
            val workId = work.opt("id").toString().trim()
            if (workId in seenIds) fail("$label 的作品 id 与前面的重复（$workId）")
            seenIds.add(workId)
            // 已完成的行只需要 id（服务端已经记下分数了）；未完成的行必须能
            // 在界面上显示成人话，也要能进评分请求。
            if (!isCompletedRow(row)) {
                if (text(work, "name").isEmpty()) fail("$label 的待评作品缺少歌名")
                if (text(work, "authorName").isEmpty()) fail("$label 的待评作品缺少歌手名")
                if (extra && !validId(work.opt("resourceId"))) {
                    fail("$label 的待评作品缺少 resourceId（无法上报听歌）")
                }
            }
            out.add(row)
        }
        return out
    }

    /** 校验 ``daily/task/get`` 的 ``data.works``。 */
    fun checkedSnapshot(data: Any?): List<JSONObject> {
        if (data !is JSONObject) fail("每日任务数据不是对象")
        return checkedRows(data.opt("works"), extra = false)
    }

    /**
     * 是否已评过。与 [NeteaseApi.isCompleted] 同一套判定：服务端各接口的
     * ``completed`` 可能是 Boolean / 0-1 / "true"，有分数也说明评过。
     */
    private fun isCompletedRow(row: JSONObject): Boolean {
        val flag = when (val value = row.opt("completed")) {
            is Boolean -> value
            is Number -> value.toInt() != 0
            is String -> value == "1" || value.equals("true", true) || value.equals("yes", true)
            else -> false
        }
        if (flag) return true
        val score = row.opt("score")
        return score != null && score !== JSONObject.NULL && score.toString().isNotBlank()
    }
}
