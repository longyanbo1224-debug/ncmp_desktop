"""任务数据的**硬校验**层：拿到服务端给的行，先验货，再决定要不要提交。

为什么需要它
------------
评分是**写操作**，一旦提交就永久留在账号上、撤不回来。所以服务端给的数据
只要有一处说不清（缺 id、缺歌名、id 重复、完成状态不是布尔值），正确的做法
是**一首都不提交**，而不是「跳过坏的那条继续评」——

* 缺 id：提交出去评的不知道是哪首歌，回查也确认不了（``_confirm_rated``
  缺 id 直接返回 False），重跑必然重复评分；
* id 重复：两行指向同一首歌，第二行提交就是重复评分；
* ``completed`` 不是布尔：``bool("false")`` 是 True，待评的歌会被当成已评，
  本轮直接少评；
* 额外任务缺 ``resourceId``：听歌上报发不出去，评分阶段必然失败。

这些都是「宁可今天不评，也不能评错」的判定，所以统一在这里抛
:class:`~core.utils.errors.TaskError`，由上层中止本轮。

字段名以接口实际返回为准（``daily/task/get`` 与 ``extra/wait/evaluate/work/list``）。
"""
from __future__ import annotations

from typing import Any, Iterable, List

from core.utils.errors import TaskError

#: 判定「这是个有效 id」的取值：不能是 None、空串、"null"/"none" 这种字符串
_INVALID_ID_TEXT = ("", "none", "null", "undefined")


def valid_id(value: Any) -> bool:
    """``value`` 能不能当作品 id 用。

    JSON ``null`` 被旧代码读成字符串 ``"None"``/``"null"`` 的坑在这里拦掉：
    这类值会让所有缺 id 的歌共用同一个去重键，评上一首后其余全被当成已评。
    """
    if value is None or isinstance(value, bool):
        return False
    text = str(value).strip()
    return text.lower() not in _INVALID_ID_TEXT


def _fail(what: str) -> "TaskError":
    return TaskError(
        f"服务端返回的任务数据有问题：{what}。"
        "为避免评错或重复评分，今天先不提交任何评分。"
    )


def checked_rows(rows: Any, *, extra: bool = False) -> List[dict]:
    """逐条校验任务行，返回原列表（不改动内容）。

    :param rows: 接口返回的 ``data`` / ``data.works``。
    :param extra: 额外任务清单额外要求 ``work.resourceId``（听歌上报要用）。
    :raises TaskError: 任何一条不满足就抛，**调用方必须中止本轮**。
    """
    if rows is None:
        return []
    if not isinstance(rows, (list, tuple)):
        raise _fail("任务列表不是数组")

    out: List[dict] = []
    seen_ids: set = set()
    for index, row in enumerate(rows):
        label = f"第 {index + 1} 条"
        if not isinstance(row, dict):
            raise _fail(f"{label}不是对象")

        # ``completed`` 必须是真正的布尔：``bool("false")`` 是 True，
        # 会把待评的歌当成已评，本轮直接少评一首。
        if "completed" in row and type(row["completed"]) is not bool:
            raise _fail(f"{label}的完成状态不是布尔值")

        work = row.get("work")
        if not isinstance(work, dict):
            raise _fail(f"{label}缺少作品信息")

        if not valid_id(work.get("id")):
            raise _fail(f"{label}的作品缺少 id")

        work_id = str(work.get("id")).strip()
        if work_id in seen_ids:
            raise _fail(f"{label}的作品 id 与前面的重复（{work_id}）")
        seen_ids.add(work_id)

        # 已完成的行只需要 id（服务端已经记下分数了）；未完成的行必须能
        # 在界面上显示成人话，也要能进评分请求。
        completed = bool(row.get("completed"))
        if not completed:
            for field, shown in (("name", "歌名"), ("authorName", "歌手名")):
                value = work.get(field)
                if not isinstance(value, str) or not value.strip():
                    raise _fail(f"{label}的待评作品缺少{shown}")
            if extra and not valid_id(work.get("resourceId")):
                raise _fail(f"{label}的待评作品缺少 resourceId（无法上报听歌）")

        out.append(row)
    return out


def checked_snapshot_data(data: Any) -> List[dict]:
    """校验 ``daily/task/get`` 的 ``data.works``。"""
    if not isinstance(data, dict):
        raise _fail("每日任务数据不是对象")
    return checked_rows(data.get("works"), extra=False)


def rows_of(response: Any) -> List[dict]:
    """从 ``extra/wait/evaluate/work/list`` 的响应里取出并校验清单。"""
    if not isinstance(response, dict):
        raise _fail("额外任务响应不是对象")
    return checked_rows(response.get("data"), extra=True)
