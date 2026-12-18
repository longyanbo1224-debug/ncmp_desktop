"""Encode requests for the partner service. No network access here.

与 :class:`core.signer.Signer` 用的是同一套常量（modulus / iv / aes_key）和同一个
``{"params", "encSecKey"}`` 输出格式，区别只在 padding：这里用标准 PKCS#7，
对非 ASCII 的 JSON 也不会算错块长。
"""

import base64
import json
import secrets
import string

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad


#: 与 ``Signer.modulus`` 完全一致
_MODULUS = int(
    "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea"
    "8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c"
    "3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece"
    "0462db0a22b8e7", 16)
_IV = b"0102030405060708"
_AES_KEY = b"0CoJUm6Qyw8W8jud"


def encode(data: dict) -> dict:
    key = "".join(secrets.choice(string.ascii_letters + string.digits)
                  for _ in range(16)).encode()

    def encrypt(value, password):
        cipher = AES.new(password, AES.MODE_CBC, _IV)
        return base64.b64encode(cipher.encrypt(pad(value, AES.block_size)))

    first = encrypt(json.dumps(data).encode(), _AES_KEY)
    encrypted_key = pow(int.from_bytes(key[::-1], "big"), 65537, _MODULUS)
    return {"params": encrypt(first, key).decode(),
            "encSecKey": format(encrypted_key, "0256x")}
