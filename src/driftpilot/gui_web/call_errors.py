"""画面から呼ぶ操作の誤りの種類(REQ-403 / ADR-0265)。

compare_api.py と、そこから分けた部品(table_filters.py)が同じ例外を使うための小さな置き場。
循環する import を作らないよう、ほかのモジュールは読まない。
"""


class BadRequest(Exception):
    """画面から受け取った引数の形が違う。"""
