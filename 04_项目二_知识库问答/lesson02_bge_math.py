"""2026-12-14 净室（clean-room）重写。依据 SPEC-v2 实现分词、权重读取和 BGE 前向计算。

调用方注入 torch。检索指令 PREFIX 由调用方按需拼接。
"""

import json
import math
import struct
import unicodedata

__all__ = ["PREFIX", "cjk", "white", "punct", "wordpiece", "readweights", "infer"]

PREFIX = "为这个句子生成表示以用于检索相关文章："

_MAX_LENGTH = 512
_HIDDEN = 512
_HEADS = 8
_HEAD_SIZE = _HIDDEN // _HEADS
_INTERMEDIATE = 2048
_LAYERS = 4
_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2A6DF),
    (0x2A700, 0x2CEAF),
    (0x2F800, 0x2FA1F),
)


def cjk(ch):
    code = ord(ch)
    return any(first <= code <= last for first, last in _CJK_RANGES)


def white(ch):
    return ch in " \t\n\r" or unicodedata.category(ch) == "Zs"


def punct(ch):
    code = ord(ch)
    return (
        33 <= code <= 47
        or 58 <= code <= 64
        or 91 <= code <= 96
        or 123 <= code <= 126
        or unicodedata.category(ch).startswith("P")
    )


def _basic_words(text):
    """控制字符直接跳过，空白则结束当前词，包括制表符和换行。"""
    letters = []
    for ch in text:
        space = white(ch)
        if not space and (ch == "\ufffd" or unicodedata.category(ch) in ("Cc", "Cf")):
            continue
        if not space and not cjk(ch) and not punct(ch):
            letters.append(ch)
            continue
        if letters:
            yield "".join(letters)
            letters.clear()
        if not space:
            yield ch
    if letters:
        yield "".join(letters)


def _pieces(word, vocab):
    if len(word) > 100:
        return [vocab["[UNK]"]]

    result = []
    start = 0
    while start < len(word):
        prefix = "##" if start else ""
        for end in range(len(word), start, -1):
            candidate = prefix + word[start:end]
            if candidate in vocab:
                result.append(vocab[candidate])
                start = end
                break
        else:
            # 匹配失败时，已经匹配的片段也必须一并撤销。
            return [vocab["[UNK]"]]
    return result


def wordpiece(t, v: dict[str, int]) -> list[int]:
    body = []
    for word in _basic_words(t):
        body.extend(_pieces(word, v))
        if len(body) >= _MAX_LENGTH - 2:
            break
    return [v["[CLS]"]] + body[: _MAX_LENGTH - 2] + [v["[SEP]"]]


def readweights(torch, p, device):
    """按 JSON 头中的顺序读取连续存放的 safetensors 权重。"""
    with open(p, "rb") as source:
        buffer = bytearray(source.read())

    (header_size,) = struct.unpack_from("<Q", buffer)
    data_start = 8 + header_size
    header = json.loads(buffer[8:data_start])
    metadata = header.pop("__metadata__")
    assert metadata == {"format": "pt"}

    # 删除头后，所有偏移都相对于同一个可写数据区。
    del buffer[:data_start]
    formats = {"F32": (torch.float32, 4), "I64": (torch.int64, 8)}
    weights = {}
    cursor = 0
    for name, entry in header.items():
        dtype, width = formats[entry["dtype"]]
        start, end = entry["data_offsets"]
        assert start == cursor
        shape = entry["shape"]
        assert all(size > 0 for size in shape)
        count = math.prod(shape)
        assert end - start == count * width
        view = torch.frombuffer(buffer, dtype=dtype, count=count, offset=start)
        weights[name] = view.reshape(shape).to(device).clone()
        cursor = end
    assert cursor == len(buffer)
    return weights


def _expected_shapes():
    shapes = {
        "embeddings.word_embeddings.weight": (21128, _HIDDEN),
        "embeddings.position_embeddings.weight": (_MAX_LENGTH, _HIDDEN),
        "embeddings.token_type_embeddings.weight": (2, _HIDDEN),
        "embeddings.LayerNorm.weight": (_HIDDEN,),
        "embeddings.LayerNorm.bias": (_HIDDEN,),
        "embeddings.position_ids": (1, _MAX_LENGTH),
    }
    # 线性层的权重按 (输出维度, 输入维度) 排列，偏置取输出维度。
    layer_weights = {
        "attention.self.query": (_HIDDEN, _HIDDEN),
        "attention.self.key": (_HIDDEN, _HIDDEN),
        "attention.self.value": (_HIDDEN, _HIDDEN),
        "attention.output.dense": (_HIDDEN, _HIDDEN),
        "attention.output.LayerNorm": (_HIDDEN,),
        "intermediate.dense": (_INTERMEDIATE, _HIDDEN),
        "output.dense": (_HIDDEN, _INTERMEDIATE),
        "output.LayerNorm": (_HIDDEN,),
    }
    for index in range(_LAYERS):
        for component, shape in layer_weights.items():
            base = f"encoder.layer.{index}.{component}"
            shapes[base + ".weight"] = shape
            shapes[base + ".bias"] = (shape[0],)
    shapes["pooler.dense.weight"] = (_HIDDEN, _HIDDEN)
    shapes["pooler.dense.bias"] = (_HIDDEN,)
    return shapes


def _check_weights(torch, weights, device):
    expected = _expected_shapes()
    assert set(weights) == set(expected)
    for name, shape in expected.items():
        assert weights[name].shape == shape
    positions = weights["embeddings.position_ids"]
    assert torch.equal(positions, torch.arange(_MAX_LENGTH, device=device)[None, :])


def _attention(torch, query, key, value, mask, method):
    if method == "sdpa":
        return torch.nn.functional.scaled_dot_product_attention(
            query, key, value, attn_mask=mask
        )
    scores = (query @ key.transpose(-2, -1)) * 0.125
    scores = scores.masked_fill(~mask, torch.finfo(scores.dtype).min)
    return scores.softmax(dim=-1) @ value


def infer(torch, weights, v, texts, device, method="eager"):
    """返回归一化的 CPU 端 CLS 向量，以及未填充的各句 token 编号。"""
    ids_list = [wordpiece(text, v) for text in texts]
    length = max(map(len, ids_list))
    _check_weights(torch, weights, device)

    batch = len(ids_list)
    padded = [ids + [0] * (length - len(ids)) for ids in ids_list]
    token_ids = torch.tensor(padded, dtype=torch.int64, device=device)
    # 掩码取决于真实长度。词表中的 0 号 token 也可能是合法输入。
    valid = [[i < len(ids) for i in range(length)] for ids in ids_list]
    mask = torch.tensor(valid, device=device)[:, None, None, :]

    functional = torch.nn.functional

    def linear(x, name):
        return functional.linear(x, weights[name + ".weight"], weights[name + ".bias"])

    def norm(x, name):
        return functional.layer_norm(
            x, (_HIDDEN,), weights[name + ".weight"], weights[name + ".bias"], eps=1e-12
        )

    def project_heads(x, name):
        projected = linear(x, name).reshape((batch, length, _HEADS, _HEAD_SIZE))
        return projected.transpose(1, 2)

    positions = weights["embeddings.position_ids"][:, :length]
    hidden = (
        weights["embeddings.word_embeddings.weight"][token_ids]
        + weights["embeddings.position_embeddings.weight"][positions]
        + weights["embeddings.token_type_embeddings.weight"][0]
    )
    hidden = norm(hidden, "embeddings.LayerNorm")

    for index in range(_LAYERS):
        base = f"encoder.layer.{index}."
        query = project_heads(hidden, base + "attention.self.query")
        key = project_heads(hidden, base + "attention.self.key")
        value = project_heads(hidden, base + "attention.self.value")
        context = _attention(torch, query, key, value, mask, method)
        context = context.transpose(1, 2).reshape((batch, length, _HIDDEN))

        attended = linear(context, base + "attention.output.dense")
        hidden = norm(hidden + attended, base + "attention.output.LayerNorm")
        expanded = functional.gelu(linear(hidden, base + "intermediate.dense"))
        output = linear(expanded, base + "output.dense")
        hidden = norm(hidden + output, base + "output.LayerNorm")

    cls = hidden[:, 0, :]
    return functional.normalize(cls, p=2, dim=-1).cpu(), ids_list
