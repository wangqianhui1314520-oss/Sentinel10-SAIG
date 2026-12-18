"""Nine synthetic review prompts for T01 #10, using bundled demo/1.* – 9.*.

A simulation demonstrates inbox workflows only. It has no boxes, model scores,
prior human decisions, or access to inferred or imported evidence.
"""

from hashlib import sha256
from io import BytesIO
from typing import NamedTuple

from PIL import Image

ORIGIN = "模拟提示"


class Prompt(NamedTuple):
    kind: str
    camera: str
    filename: str
    title: str
    hint: str

    def digest(self, day):
        # Idempotency key is independent of copy, wording and review status.
        key = f"sentinel:simulation:{day}:{self.kind}"
        return sha256(key.encode("ascii")).hexdigest()

    def image(self, directory):
        try:
            raw = (directory / self.filename).read_bytes()
            with Image.open(BytesIO(raw), formats=("JPEG", "PNG")) as image:
                image.verify()
        except (OSError, ValueError, SyntaxError) as exc:
            raise ValueError(f"演练图 {self.filename} 缺失或损坏，请恢复 demo 目录。") from exc
        # Keep original bytes: reimporting an unchanged example stays in the demo queue.
        return raw


PROMPTS = (
    Prompt(
        "01", "A", "1.jpg", "东门客流计数待核", "放大截图，逐一清点画面中的行人，记录核对结果。"
    ),
    Prompt(
        "02", "D", "2.png", "公交车是否驶入步行区", "对照路缘和车轮位置，区分正常车道与步行区。"
    ),
    Prompt("03", "B", "3.jpg", "室内平卧姿态待核", "核对姿态和周边环境，单张图不能说明持续时间。"),
    Prompt(
        "04", "C", "4.jpg", "近距离伸臂动作待核", "核对两人间距和手臂位置，不根据单帧判断意图。"
    ),
    Prompt(
        "05", "C", "5.jpg", "广场人群分布待核", "核对人群是否集中，判断变化趋势还需要连续画面。"
    ),
    Prompt("06", "B", "6.png", "雨具轮廓待核", "查看伞面和手持物的轮廓，留意日用品引起的误报。"),
    Prompt("07", "D", "7.png", "蓝色行李箱线索", "只核对箱体颜色和拉杆外观，不比对人员身份。"),
    Prompt("08", "A", "8.png", "古装道具待核", "查看团扇和衣袖，区分普通服饰道具与包裹。"),
    Prompt("09", "D", "9.png", "检索词：红外套、黑背包", "核对服装颜色和背包是否与检索词相符。"),
)
