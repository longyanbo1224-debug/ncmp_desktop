"""ncmp desktop 的输入校验层。

评分是写操作，提交后撤不回来，所以「拿到服务端数据先验货」独立成一层，
由 :mod:`core.validators.rows` 负责。
"""
