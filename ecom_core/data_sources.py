"""混合双模数据源与零费用高保真商拍图文/动态 MP4 合成工坊（Phase 2）。"""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import time
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ecom_core.config import is_offline_demo_mode
from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path

# 本地真实公开跨境数据集快照路径与真图本地缓存目录
PUBLIC_DATASET_PATH = Path(__file__).resolve().parent.parent / "storage" / "datasets" / "public_crossborder_dataset.json"
PUBLIC_IMAGES_DIR = Path(__file__).resolve().parent.parent / "storage" / "datasets" / "images"

# 实测 HTTP 200 可达且带清晰商品实拍图的公开免登跨境数据源（url, 类目, 来源名）
_PUBLIC_SHOPIFY_ENDPOINTS: tuple[tuple[str, str, str], ...] = (
    ("https://fellowproducts.com/products.json?limit=8", "便携咖啡", "Shopify Fellow"),
    ("https://www.allbirds.com/products.json?limit=8", "运动康复", "Shopify Allbirds"),
    ("https://ridge.com/products.json?limit=8", "桌面效率", "Shopify Ridge"),
    ("https://www.beardbrand.com/products.json?limit=8", "居家收纳", "Shopify Beardbrand"),
    ("https://www.tentree.com/products.json?limit=8", "户外露营", "Shopify Tentree"),
    ("https://wildone.com/products.json?limit=8", "宠物科技", "Shopify WildOne"),
    ("https://fablepets.com/products.json?limit=8", "宠物科技", "Shopify FablePets"),
    ("https://www.snowpeak.com/products.json?limit=8", "户外露营", "Shopify SnowPeak"),
    ("https://ugmonk.com/products.json?limit=8", "桌面效率", "Shopify Ugmonk"),
)
_DUMMYJSON_URL = "https://dummyjson.com/products?limit=150"
_FAKESTORE_URL = "https://fakestoreapi.com/products"
_UCI_KAGGLE_RETAIL_CSV_URL = (
    "https://raw.githubusercontent.com/guipsamora/pandas_exercises/master/07_Visualization/Online_Retail/Online_Retail.csv"
)

# 外部英文类目 -> 平台 8 大跨境高潜力中文类目映射表
_EXTERNAL_CATEGORY_MAP: dict[str, str] = {
    "home-decoration": "智能家居",
    "furniture": "居家收纳",
    "lighting": "智能家居",
    "kitchen-accessories": "便携咖啡",
    "groceries": "便携咖啡",
    "beauty": "居家收纳",
    "fragrances": "智能家居",
    "skin-care": "居家收纳",
    "smartphones": "桌面效率",
    "laptops": "桌面效率",
    "tablets": "桌面效率",
    "mobile-accessories": "桌面效率",
    "electronics": "桌面效率",
    "sports-accessories": "运动康复",
    "sunglasses": "户外露营",
    "motorcycle": "车载数码",
    "vehicle": "车载数码",
    "mens-watches": "桌面效率",
    "womens-watches": "桌面效率",
    "jewelery": "居家收纳",
    "womens-bags": "居家收纳",
    "mens-shirts": "运动康复",
    "mens-shoes": "运动康复",
    "men's clothing": "运动康复",
    "women's clothing": "居家收纳",
}

# 8 大跨境核心品类参数化高保真仿真模板库
CATEGORY_TEMPLATES: dict[str, dict[str, Any]] = {
    "户外露营": {
        "adjectives": ["轻量化", "磁吸", "防水折叠", "钛合金", "长续航", "太阳能", "便携"],
        "nouns": ["营地氛围灯", "便携炉头", "折叠水壶", "桌面保温杯", "野营手电", "防风打火机", "天幕挂灯"],
        "cost_range": (6.5, 16.0),
        "price_mult": (3.2, 4.4),
        "palette": ((236, 242, 237), (32, 68, 52), (214, 158, 76)),
        "points": [
            "IPX5 级户外防泼水，阴雨露营环境稳定续航",
            "航空级铝合金机身，仅重 185g 轻松塞入随行包",
            "三档无极色温调光，兼具营地照明与帐篷氛围点缀",
            "USB-C 双向快充接口，应急可作随身电源",
        ],
        "points_en": [
            "IPX5 weather-resistant housing engineered for rain-ready camping and trail reliability",
            "Ultralight aerospace-grade alloy body weighs only 185g for effortless packability",
            "Stepless warm-to-daylight dimming delivers task lighting and cozy campsite ambiance",
            "Two-way USB-C fast charging port doubles as an emergency power bank outdoors",
            "Compact folding hook and shockproof bumper ensure durable setup in any terrain",
        ],
    },
    "智能家居": {
        "adjectives": ["极简", "静音", "超声波", "悬浮磁吸", "人感微光", "恒温", "天然原木"],
        "nouns": ["香薰加湿器", "悬浮小夜灯", "雷达感应台灯", "静音助眠音箱", "电子温湿度计", "无线充电底座", "桌面时钟"],
        "cost_range": (7.5, 19.0),
        "price_mult": (3.0, 4.2),
        "palette": ((244, 240, 234), (42, 52, 68), (196, 146, 98)),
        "points": [
            "22dB 图书馆级超静音运行，夜间床头完全无扰",
            "哑光金属与胡桃木拼搭，适配北欧与日式极简家装",
            "触摸滑动调光与定时自动关机，低功耗更省心",
            "礼盒防摔包装设计，兼顾自用与节日赠礼场景",
        ],
        "points_en": [
            "Whisper-quiet 22dB operation keeps bedrooms peaceful throughout the night",
            "Brushed matte alloy and natural walnut accents complement Nordic & modern decor",
            "Intuitive touch slide control with auto-shutoff timer for energy-saving convenience",
            "Drop-tested minimalist gift box packaging ready for housewarming and holidays",
            "Energy-efficient LED & mist core delivers consistent daily ambient comfort",
        ],
    },
    "宠物科技": {
        "adjectives": ["无线过滤", "低分贝", "抗菌陶瓷", "防打翻", "智能感应", "双耳可视"],
        "nouns": ["宠物循环饮水机", "慢食陶碗", "便携喂食水杯", "静音磨甲器", "浮毛粘滚梳", "冻干密封罐"],
        "cost_range": (6.0, 18.0),
        "price_mult": (3.3, 4.5),
        "palette": ((236, 244, 246), (26, 74, 94), (232, 138, 92)),
        "points": [
            "食品级 304 不锈钢/高温釉陶瓷，拒绝黑下巴隐患",
            "水电彻底分离无线水泵，整机拆洗仅需 10 秒",
            "三重椰壳活性炭过滤芯，持续保持水质甘甜清澈",
            "45 天长效锂电待机，客厅摆放告别杂乱电源线",
        ],
        "points_en": [
            "Food-grade 304 stainless steel and glazed ceramic materials help prevent chin acne",
            "Cable-free magnetic pump disassembles in 10 seconds for effortless deep cleaning",
            "Triple coconut-shell activated carbon filter keeps drinking water fresh and pure",
            "Long-lasting rechargeable battery runs up to 45 days without tangled cords",
            "Anti-slip silicone base and chew-safe rounded edges suit playful cats and dogs",
        ],
    },
    "便携咖啡": {
        "adjectives": ["手摇CNC", "便携萃取", "温显细嘴", "双层真空", "意式压粉", "防滑磁吸"],
        "nouns": ["手冲咖啡壶", "便携浓缩杯", "电子咖啡秤", "折叠滤杯", "陶瓷随行杯", "定压粉锤"],
        "cost_range": (7.0, 20.0),
        "price_mult": (3.2, 4.3),
        "palette": ((243, 237, 230), (62, 42, 34), (186, 122, 64)),
        "points": [
            "420 精钢五轴 CNC 磨芯，研磨粒径均匀低细粉",
            "15Bar 黄金萃取压力，户外 60 秒出品绵密油脂",
            "食品级 316 内胆锁温 8 小时，清洗零残味",
            "紧凑柱形机身设计，可直接放入车载水杯槽",
        ],
        "points_en": [
            "Precision-machined stainless core ensures uniform extraction and balanced sweetness",
            "Double-wall insulated body locks beverage temperature for up to 8 hours cleanly",
            "Gooseneck pour-over spout delivers steady, accurate flow control for specialty coffee",
            "Travel-friendly silhouette fits seamlessly into standard cup holders and daypacks",
            "Easy-rinse food-safe interior resists flavor transfer across roast profiles",
        ],
    },
    "桌面效率": {
        "adjectives": ["铝合金折叠", "磁吸模块化", "双面羊皮", "无极阻尼", "人体工学", "极窄边框"],
        "nouns": ["显示器增高架", "桌面集线盒", "金属笔筒底座", "数显计时器", "折叠笔记本支架", "桌面氛围挂灯"],
        "cost_range": (5.5, 16.5),
        "price_mult": (3.1, 4.4),
        "palette": ((238, 240, 244), (36, 42, 56), (82, 124, 196)),
        "points": [
            "高强度 CNC 阳极氧化铝材，稳固承重不晃动",
            "底部隐藏理线槽设计，瞬间释放 40% 桌面空间",
            "精密无极阻尼转轴，单手开合俯仰角顺滑定位",
            "适配常见笔记本与平板尺寸，办公居家双场景通吃",
        ],
        "points_en": [
            "CNC anodized aluminum chassis offers wobble-free support for daily desk workflows",
            "Integrated cable routing channel clears up to 40% of desktop workspace clutter",
            "Stepless friction hinge lets you adjust viewing angles smoothly with one hand",
            "Modular everyday footprint pairs effortlessly with laptops, tablets, and keyboards",
            "Micro-textured protective pads prevent scratches on premium aluminum devices",
        ],
    },
    "运动康复": {
        "adjectives": ["掌心迷你", "恒温热敷", "硅胶高弹", "筋膜深层", "磁吸调节", "防汗亲肤"],
        "nouns": ["肩颈热敷带", "足底筋膜滚轮", "口袋放松仪", "阻力训练带套装", "平衡软垫", "计数跳绳"],
        "cost_range": (6.0, 15.0),
        "price_mult": (3.3, 4.6),
        "palette": ((235, 243, 242), (24, 72, 74), (72, 168, 150)),
        "points": [
            "3 秒石墨烯均匀升温，三档舒缓运动后紧绷酸痛",
            "机身轻盈便携，健身房与办公室午休随时可用",
            "高回弹亲肤液态硅胶表面，防汗易擦拭久用不老化",
            "超静音无刷电机，办公间隙使用也不影响邻座",
        ],
        "points_en": [
            "Breathable ergonomic construction relieves post-workout tension and daily fatigue",
            "Featherweight travel profile slides easily into gym bags and carry-on luggage",
            "Sweat-resistant, skin-safe outer finish wipes clean quickly after intense sessions",
            "Low-noise structural support maintains comfort at the gym, trail, or office",
            "Reinforced stitching and resilient cushioning retain shape across daily miles",
        ],
    },
    "车载数码": {
        "adjectives": ["超强磁吸", "低温快充", "真空吸附", "金属编织", "隐藏式", "夜光显示"],
        "nouns": ["出风口磁吸支架", "折叠车载香薰", "高吸力迷你吸尘器", "双口数显车充", "遮阳隔热伞", "后座挂钩收纳"],
        "cost_range": (5.0, 14.0),
        "price_mult": (3.4, 4.8),
        "palette": ((234, 237, 242), (30, 38, 52), (108, 148, 212)),
        "points": [
            "N52 阵列强磁稳固吸附，颠簸山路急刹零脱落",
            "全金属磨砂质感，无缝融入现代汽车中控内饰",
            "360 度万向球头调节，横竖屏导航单手一秒切换",
            "内置过温过压保护芯片，守护车载充电安全",
        ],
        "points_en": [
            "High-strength N52 magnetic array locks securely even across bumpy road conditions",
            "Matte brushed metal body blends naturally with modern vehicle cockpit trims",
            "360-degree ball joint allows one-handed portrait and landscape navigation shifts",
            "Multi-layer surge and thermal protection chip safeguards fast in-car charging",
            "Compact footprint keeps air vents clear and dashboard visibility unobstructed",
        ],
    },
    "居家收纳": {
        "adjectives": ["天然胡桃木", "加厚亚克力", "磁吸叠放", "免打孔", "抽拉静音", "防水硅胶"],
        "nouns": ["首饰分格盒", "桌面折叠托盘", "厨房旋转调料盘", "壁挂钥匙架", "衣柜分层隔板", "纸巾收纳盒"],
        "cost_range": (4.5, 13.0),
        "price_mult": (3.4, 4.6),
        "palette": ((245, 241, 235), (74, 58, 44), (176, 134, 92)),
        "points": [
            "榫卯与隐藏强磁拼合结构，收纳容量按需自由叠加",
            "严选温润木纹与防刮内衬，保护眼镜腕表不留划痕",
            "极简无标签纯色外观，百搭卫浴、玄关与梳妆台",
            "平板折叠发货体积小，跨境头程物流成本极低",
        ],
        "points_en": [
            "Modular interlocking compartments adapt cleanly to jewelry, skincare, and daily carry",
            "Soft scratch-free interior lining protects watches, eyewear, and delicate accessories",
            "Unbranded minimalist solid finish suits vanities, entryways, and modern bathrooms",
            "Space-saving flat-pack geometry lowers cross-border fulfillment volume and damage risk",
            "Water-resistant washable surface makes daily maintenance quick and effortless",
        ],
    },
}

_BRAND_STRIP_WORDS = (
    "apple", "iphone", "nike", "adidas", "dyson", "fellow", "allbirds", "ridge",
    "beardbrand", "tentree", "wild one", "fable", "snow peak", "ugmonk",
    "bellroy", "peak design", "sony", "samsung", "fjallraven", "essence",
    "annibale colombo", "calvin klein", "chanel", "dior", "gucci",
)

# 常见跨境选品英文形容词/材质词 -> 自然简体中文映射
_EN_MODIFIER_MAP: tuple[tuple[str, str], ...] = (
    ("matte black", "哑光黑"),
    ("matte white", "哑光白"),
    ("stainless steel", "不锈钢"),
    ("borosilicate glass", "高硼硅玻璃"),
    ("merino wool", "美利奴羊毛"),
    ("walnut wood", "天然胡桃木"),
    ("solid wood", "实木"),
    ("organic cotton", "有机棉"),
    ("insulated", "双层保温"),
    ("electric", "电动控温"),
    ("stovetop", "明火手冲"),
    ("pour-over", "手冲"),
    ("pour over", "手冲"),
    ("gooseneck", "细嘴控流"),
    ("double wall", "双层真空"),
    ("titanium", "钛合金"),
    ("ceramic", "陶瓷"),
    ("bamboo", "竹木"),
    ("walnut", "胡桃木"),
    ("oak", "橡木"),
    ("leather", "植鞣皮"),
    ("canvas", "重磅帆布"),
    ("cotton", "纯棉"),
    ("silicone", "亲肤硅胶"),
    ("magnetic", "磁吸"),
    ("wireless", "无线"),
    ("portable", "便携"),
    ("folding", "折叠"),
    ("foldable", "可折叠"),
    ("collapsible", "可折叠"),
    ("minimalist", "极简"),
    ("modern", "现代"),
    ("classic", "经典"),
    ("essential", "日常精选"),
    ("everyday", "日常"),
    ("compact", "紧凑型"),
    ("ultralight", "超轻"),
    ("lightweight", "轻量化"),
    ("waterproof", "防水"),
    ("heavyweight", "重磅"),
    ("travel", "随行"),
    ("smart", "智能"),
    ("digital", "数显"),
    ("black", "曜石黑"),
    ("white", "纯净白"),
    ("silver", "拉丝银"),
    ("gold", "香槟金"),
    ("green", "森系绿"),
    ("blue", "深海蓝"),
    ("grey", "高级灰"),
    ("gray", "高级灰"),
    ("brown", "胡桃棕"),
    ("red", "砖红"),
)

# 常见跨境选品英文核心名词 -> 地道简体中文商品词映射
_EN_NOUN_MAP: tuple[tuple[str, str], ...] = (
    ("coffee maker", "滴滤咖啡机"),
    ("french press", "法压咖啡壶"),
    ("pour-over kettle", "手冲壶"),
    ("electric kettle", "温控手冲壶"),
    ("kettle", "手冲壶"),
    ("grinder", "磨豆机"),
    ("espresso blend", "意式咖啡豆"),
    ("espresso", "意式浓缩杯"),
    ("tumbler", "随行保温杯"),
    ("carafe", "咖啡分享壶"),
    ("dripper", "手冲滤杯"),
    ("powder canister", "控粉美妆蜜粉盒"),
    ("canister", "密封储豆罐"),
    ("mug", "陶瓷马克杯"),
    ("scale", "手冲电子秤"),
    ("thermometer", "咖啡测温计"),
    ("matcha", "宇治手冲抹茶"),
    ("filter", "精品单品咖啡豆"),
    ("roast", "精品单品咖啡豆"),
    ("wallet", "防盗金属卡包"),
    ("keycase", "便携钥匙包"),
    ("keychain", "金属钥匙扣"),
    ("passport", "旅行护照片夹"),
    ("pen", "精密金属签字笔"),
    ("organizer", "分格桌面收纳盒"),
    ("desk tray", "桌面收纳托盘"),
    ("tray", "极简收纳托盘"),
    ("stand", "桌面稳固支架"),
    ("riser", "显示器增高架"),
    ("desk mat", "羊毛桌面桌垫"),
    ("mat", "防滑桌面垫"),
    ("analog", "效率计时卡片座"),
    ("card", "效率任务卡座"),
    ("lamp", "护眼氛围台灯"),
    ("lantern", "户外营地灯"),
    ("light", "桌面氛围灯"),
    ("candle", "家居香氛蜡烛"),
    ("diffuser", "微米香薰机"),
    ("backpack", "通勤防泼双肩包"),
    ("tote", "日常帆布托特包"),
    ("bag", "便携随行包"),
    ("bottle", "户外运动水壶"),
    ("flask", "轻量化保温壶"),
    ("cooler", "露营保温箱"),
    ("chair", "户外折叠椅"),
    ("table", "便携折叠桌"),
    ("tent", "轻量露营帐篷"),
    ("stove", "便携卡式炉"),
    ("runner", "轻量透气跑鞋"),
    ("sneaker", "日常轻便运动鞋"),
    ("shoe", "透气休闲鞋"),
    ("lounger", "一脚蹬休闲鞋"),
    ("mystery box", "环保户外服饰礼盒"),
    ("ankle sock", "防磨运动短袜"),
    ("sock", "日常运动棉袜"),
    ("short", "速干运动短裤"),
    ("hoodie", "重磅休闲连帽衫"),
    ("jacket", "户外防风夹克"),
    ("tee", "亲肤纯棉打底衫"),
    ("shirt", "通勤修身衬衫"),
    ("harness", "舒适宠物胸背带"),
    ("leash", "防缠绕宠物牵引绳"),
    ("collar", "轻质宠物项圈"),
    ("carrier", "透气宠物外出包"),
    ("crate", "原木极简宠物屋"),
    ("bowl", "防打翻宠物食碗"),
    ("feeder", "定量宠物喂食器"),
    ("toy", "耐咬互动宠物玩具"),
    ("dispenser", "便携宠物拾便器"),
    ("poop bag", "可降解拾便袋"),
    ("bed", "现代实木卧床"),
    ("decoration", "极简摆件装饰"),
    ("plant", "仿真北欧绿植摆件"),
    ("spatula", "天然竹木料理铲"),
    ("pan", "不粘手冲奶锅"),
    ("spoon", "不锈钢长柄勺"),
    ("mixer", "桌面手持搅拌器"),
    ("toaster", "复古双槽烤面包机"),
    ("blender", "便携榨汁料理杯"),
    ("echo", "智能语音桌面音箱"),
    ("football", "标准训练橄榄球"),
    ("baseball", "休闲训练棒球"),
    ("basketball", "室内外耐磨篮球"),
    ("serum", "植萃修护精华液"),
    ("cleanser", "温和净澈洁面乳"),
    ("beard oil", "植物润护须发油"),
    ("oil", "天然植物护理油"),
    ("balm", "柔润保湿护发膏"),
    ("cream", "植萃滋润修护霜"),
    ("pomade", "哑光轻盈定型发蜡"),
    ("brush", "木柄护理梳"),
    ("comb", "便携护理梳"),
    ("perfume", "木质调淡雅香氛"),
    ("eau de", "经典调淡雅香氛"),
    ("noir", "夜韵淡雅香氛"),
    ("jadore", "花果调淡雅香氛"),
    ("fragrance", "植萃居家香氛"),
    ("mascara", "纤长持妆睫毛膏"),
    ("eyeshadow", "大地色眼影盘"),
    ("lipstick", "丝绒柔雾口红"),
    ("powder", "轻透定妆蜜粉"),
    ("mirror", "台式LED化妆镜"),
    ("sofa", "现代北欧布艺沙发"),
    ("nightstand", "实木床头柜"),
    ("watch", "极简石英腕表"),
    ("headphones", "主动降噪头戴耳机"),
    ("earbuds", "无线蓝牙降噪耳机"),
    ("speaker", "桌面蓝牙音箱"),
    ("laptop", "轻薄办公笔记本"),
    ("smartphone", "全网通智能手机"),
    ("tablet", "高清护眼平板"),
    ("charger", "氮化镓快充头"),
    ("glasses", "手工太阳墨镜"),
    ("sunglasses", "偏光户外太阳镜"),
    ("gold", "轻奢金属饰品"),
    ("silver", "925银极简饰品"),
    ("ring", "极简925银饰戒"),
    ("necklace", "轻奢锁骨项链"),
)

_NEUTRAL_SAFE_MODS = ("高颜值", "日常精选", "品质经典", "极简风", "人气好物")


def _translate_public_title_to_zh(raw_en_title: str, category: str, audience_hint: str = "") -> str:
    """将海外抓取的英文商品标题规范转换为地道简洁的简体中文后台名称（杜绝叠词与错误搭配）。"""
    text = raw_en_title or ""
    for b in _BRAND_STRIP_WORDS:
        text = re.sub(rf"\b{re.escape(b)}\b", " ", text, flags=re.IGNORECASE)
    text_low = " ".join(text.lower().replace("_", " ").replace("-", " ").replace("'", "").split())

    mods: list[str] = []
    for en_mod, zh_mod in _EN_MODIFIER_MAP:
        if re.search(rf"\b{re.escape(en_mod)}\b", text_low) and zh_mod not in mods:
            mods.append(zh_mod)
            if len(mods) >= 2:
                break

    noun_zh = ""
    for en_noun, zh_n in _EN_NOUN_MAP:
        if re.search(rf"\b{re.escape(en_noun)}s?\b", text_low):
            noun_zh = zh_n
            break

    hint_low = (audience_hint or "").lower()
    if not noun_zh:
        if "fragrance" in hint_low or "perfume" in hint_low:
            noun_zh = "淡雅居家香氛"
        elif "beauty" in hint_low or "skin" in hint_low:
            noun_zh = "日常美妆好物"
        elif "jewel" in hint_low:
            noun_zh = "轻奢金属配饰"
        elif "shirt" in hint_low or "cloth" in hint_low:
            noun_zh = "质感日常服饰"
        elif "coffee" in hint_low or "tea" in hint_low:
            noun_zh = "手冲精品咖啡豆"
        elif "pet" in hint_low or "dog" in hint_low:
            noun_zh = "宠物外出随行装备"
        else:
            tpl = CATEGORY_TEMPLATES.get(category) or CATEGORY_TEMPLATES["居家收纳"]
            noun_zh = tpl["nouns"][abs(hash(raw_en_title)) % len(tpl["nouns"])]

    # 避免修饰词与核心名词重叠（例如 "温控" + "手冲壶" 中包含重叠前缀）
    clean_mods: list[str] = []
    for m in mods:
        if m not in noun_zh and not any(m[i : i + 2] in noun_zh for i in range(max(0, len(m) - 1))):
            clean_mods.append(m)

    if not clean_mods:
        is_lifestyle = any(
            k in f"{hint_low} {text_low}"
            for k in (
                "beauty", "fragrance", "skin", "jewel", "cloth", "shirt", "apparel",
                "coffee", "tea", "sock", "harness", "leash", "collar", "toy", "pet", "dog", "cat", "mystery",
                "bed", "sofa", "spatula", "echo", "football", "baseball", "basketball", "furniture", "kitchen",
            )
        )
        if is_lifestyle:
            fallback_mod = _NEUTRAL_SAFE_MODS[abs(hash(raw_en_title)) % len(_NEUTRAL_SAFE_MODS)]
        else:
            tpl = CATEGORY_TEMPLATES.get(category) or CATEGORY_TEMPLATES["居家收纳"]
            fallback_mod = tpl["adjectives"][abs(hash(raw_en_title + category)) % len(tpl["adjectives"])]
        if fallback_mod not in noun_zh:
            clean_mods.append(fallback_mod)

    zh_title = f"{''.join(clean_mods)}{noun_zh}"
    return zh_title[:24]


_CATEGORY_EN_FALLBACK: dict[str, str] = {
    "户外露营": "Outdoor Gear",
    "智能家居": "Smart Home",
    "宠物科技": "Pet Care",
    "便携咖啡": "Pour-Over Coffee",
    "桌面效率": "Desk Essential",
    "运动康复": "Active Recovery",
    "车载数码": "Auto Tech",
    "居家收纳": "Home Living",
}


def _sanitize_public_title(raw_title: str, category: str) -> str:
    """为海外商城保留去品牌合规后的地道英文商品名（绝不混入中文类目名）。"""
    cleaned = raw_title
    for b in _BRAND_STRIP_WORDS:
        cleaned = re.sub(rf"\b{re.escape(b)}\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.replace(" - ", " ").strip(" -—|/").split())
    en_cat = _CATEGORY_EN_FALLBACK.get(category, "Home Living")
    if len(cleaned) < 2:
        cleaned = f"Minimalist {en_cat}"
    elif len(cleaned.split()) == 1 and len(cleaned) < 5:
        cleaned = f"Minimalist {cleaned}"
    return cleaned[:64]


def generate_sim_candidates(
    niche: str = "",
    count: int = 6,
    offset: int = 0,
    seed: int | None = None,
) -> list[dict[str, Any]]:
    """按 8 大跨境高潜力品类参数化生成高保真候选爆品（100% 确定性无侵权词）。"""
    rng = random.Random(seed if seed is not None else (hash(niche) + offset))
    cats = list(CATEGORY_TEMPLATES.keys())
    matched_cats = [c for c in cats if niche and (niche in c or any(k in niche for k in c[:2]))]
    pool_cats = matched_cats or cats

    results: list[dict[str, Any]] = []
    for i in range(max(1, int(count))):
        idx = offset + i
        cat = pool_cats[idx % len(pool_cats)]
        tpl = CATEGORY_TEMPLATES[cat]
        adj = tpl["adjectives"][(idx + rng.randint(0, 2)) % len(tpl["adjectives"])]
        noun = tpl["nouns"][(idx // max(1, len(pool_cats)) + idx) % len(tpl["nouns"])]
        suffix = f" Pro-{idx + 1}" if idx >= len(cats) * len(tpl["nouns"]) else ""
        title = f"{adj}{noun}{suffix}"

        c_lo, c_hi = tpl["cost_range"]
        m_lo, m_hi = tpl["price_mult"]
        cost = round(c_lo + ((idx * 17 + rng.randint(0, 99)) % 100) / 100.0 * (c_hi - c_lo), 2)
        mult = m_lo + ((idx * 13 + rng.randint(0, 99)) % 100) / 100.0 * (m_hi - m_lo)
        price = round(cost * mult, 2)
        price = round(max(cost + 12.0, price)) - 0.01  # 贴近海外 $X9.99 定价心理
        margin_pct = round(((price - cost) / price) * 100.0, 1)
        score = min(98, max(78, 82 + (idx * 7) % 15))

        results.append(
            {
                "title": title,
                "category": cat,
                "brand": "NOVA STUDIO",
                "estimated_cost_usd": cost,
                "suggested_price_usd": price,
                "estimated_margin_pct": margin_pct,
                "score": score,
                "selling_points": list(tpl["points"]),
                "target_audience": f"注重设计美感与实用效率的欧美独立站{cat}消费人群",
                "image_prompt": f"纯白无缝极简影棚桌面，{title}居中特写，自然柔和窗边侧逆光，细腻材质高光，商业电商主图质感，比例1:1",
                "video_prompt": f"固定主图首帧缓慢推进，{title}主体保持不变，微距展现材质纹理与柔和光影移动，节奏舒缓，高质感短片",
                "source_type": "sim",
                "recommended_video_size": "768P" if margin_pct < 72 else "2K",
                "video_roi_reason": f"毛利率 {margin_pct}% · 类目 {cat} 短视频转化增益显著",
            }
        )
    return results


def _map_uci_title_category(title: str) -> str:
    """将 UCI/Kaggle Online Retail 英文商品名精确映射到 8 大中文跨境品类。"""
    up = title.upper()
    if any(k in up for k in ("LANTERN", "TORCH", "CAMP", "BOTTLE", "FLASK", "THERMOS")):
        return "户外露营"
    if any(k in up for k in ("COFFEE", "MUG", "TEAPOT", "CUP", "TEA ", "CAKE", "KITCHEN")):
        return "便携咖啡"
    if any(k in up for k in ("LAMP", "LIGHT", "CANDLE", "HOLDER", "NIGHT", "CLOCK", "DECOR")):
        return "智能家居"
    if any(k in up for k in ("PET", "DOG", "CAT")):
        return "宠物科技"
    if any(k in up for k in ("BAG", "PEN", "NOTE", "DESK", "STAND", "PENCIL", "SCISSOR")):
        return "桌面效率"
    if any(k in up for k in ("MAT", "MASSAGE", "SPORT", "BAND", "WARMER")):
        return "运动康复"
    if any(k in up for k in ("CAR", "KEYRING", "CHARG", "USB")):
        return "车载数码"
    return "居家收纳"


def _build_public_item(
    *,
    raw_title: str,
    category: str,
    price_usd: float,
    source_name: str,
    source_type: str,
    source_url: str,
    audience_hint: str = "",
    reference_image_url: str = "",
    score: int = 88,
    historical_orders: int = 0,
) -> dict[str, Any]:
    """统一标准化清洗外部公开跨境商品记录，保证全源 Schema 完全一致且中英严格分离。"""
    cat = category if category in CATEGORY_TEMPLATES else "居家收纳"
    en_title = _sanitize_public_title(raw_title, cat)
    zh_title = _translate_public_title_to_zh(raw_title, cat, audience_hint=audience_hint)
    sell_p = round(max(14.99, min(149.99, float(price_usd or 39.99))), 2)
    cost = round(max(4.2, min(sell_p * 0.34, sell_p * 0.27)), 2)
    margin_pct = round(((sell_p - cost) / sell_p) * 100.0, 1) if sell_p > cost else 70.0
    tpl = CATEGORY_TEMPLATES[cat]
    return {
        "title": zh_title,
        "title_zh": zh_title,
        "title_en": en_title,
        "category": cat,
        "brand": "NOVA STUDIO",
        "estimated_cost_usd": cost,
        "suggested_price_usd": sell_p,
        "estimated_margin_pct": margin_pct,
        "score": max(76, min(98, int(score))),
        "selling_points": list(tpl["points"]),
        "selling_points_en": list(tpl.get("points_en") or tpl["points"]),
        "target_audience": f"海外独立站{audience_hint or cat}垂类消费人群",
        "image_prompt": f"纯白极简影棚，{zh_title}产品高清平视摄影，自然柔和投影，真实质感细节，无水印文字",
        "video_prompt": f"围绕{zh_title}做缓慢平滑推近微距拍摄，光影自然流动，突出表面工艺细节",
        "source_type": source_type,
        "source_name": source_name,
        "source_url": source_url,
        "reference_image_url": reference_image_url,
        "historical_orders": int(historical_orders),
        "recommended_video_size": "2K" if margin_pct >= 72 else "768P",
        "video_roi_reason": f"源自 {source_name} 真实交易对标（毛利率 {margin_pct}%）",
    }


async def download_real_product_image(
    client: httpx.AsyncClient,
    url: str,
    save_path: Path,
    max_dim: int = 800,
) -> bool:
    """下载真实海外商品实拍图并规范化转存为本地 JPEG（严禁任何假图降级）。"""
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return False
    if save_path.is_file() and save_path.stat().st_size > 2048:
        return True
    try:
        resp = await client.get(clean_url)
        if resp.status_code != 200 or len(resp.content) < 512:
            return False
        img = Image.open(BytesIO(resp.content))
        img.load()
        if min(img.size) < 80:
            return False
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (248, 249, 251))
            bg.paste(rgba, mask=rgba.split()[3])
            rgb = bg
        else:
            rgb = img.convert("RGB")
        if max(rgb.size) > max_dim:
            rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(save_path, format="JPEG", quality=90, optimize=True)
        return save_path.is_file() and save_path.stat().st_size > 1024
    except Exception:
        return False


def find_cached_category_image(category: str = "", seed_index: int = 0) -> Path | None:
    """从已落盘的真实公开商品图库中检索同类目可用本地实拍图。"""
    if not PUBLIC_DATASET_PATH.is_file():
        return None
    try:
        data = json.loads(PUBLIC_DATASET_PATH.read_text(encoding="utf-8"))
        products = data.get("products") if isinstance(data, dict) else None
        if not isinstance(products, list) or not products:
            return None
        base_root = Path(__file__).resolve().parent.parent
        matched: list[Path] = []
        any_valid: list[Path] = []
        for it in products:
            rel = str(it.get("local_image_path") or "").strip()
            if not rel:
                continue
            cand = (base_root / rel) if not Path(rel).is_absolute() else Path(rel)
            if cand.is_file() and cand.stat().st_size > 1024:
                any_valid.append(cand)
                if category and str(it.get("category") or "") == category:
                    matched.append(cand)
        pool = matched or any_valid
        if not pool:
            return None
        return pool[abs(int(seed_index)) % len(pool)]
    except Exception:
        return None


async def _fetch_one_shopify_json(
    client: httpx.AsyncClient,
    url: str,
    default_category: str,
    source_name: str = "Shopify Fellow",
) -> list[dict[str, Any]]:
    try:
        resp = await client.get(url)
        if resp.status_code != 200:
            return []
        data = resp.json()
        products = data.get("products") if isinstance(data, dict) else None
        if not isinstance(products, list):
            return []
        out: list[dict[str, Any]] = []
        for p in products:
            if not isinstance(p, dict):
                continue
            raw_title = str(p.get("title") or "").strip()
            if not raw_title:
                continue
            variants = p.get("variants") if isinstance(p.get("variants"), list) else []
            raw_price = 0.0
            if variants and isinstance(variants[0], dict):
                try:
                    raw_price = float(variants[0].get("price") or 0.0)
                except Exception:
                    raw_price = 0.0
            if raw_price <= 0:
                raw_price = 39.99
            imgs = p.get("images") if isinstance(p.get("images"), list) else []
            first_img = str(imgs[0].get("src") or "") if imgs and isinstance(imgs[0], dict) else ""
            if not first_img.startswith(("http://", "https://")):
                continue
            ptype = str(p.get("product_type") or "").strip()
            out.append(
                _build_public_item(
                    raw_title=raw_title,
                    category=default_category,
                    price_usd=raw_price,
                    source_name=source_name,
                    source_type="shopify_public",
                    source_url=url.split("/products.json")[0],
                    audience_hint=ptype,
                    reference_image_url=first_img,
                    score=89,
                )
            )
        return out
    except Exception:
        return []


async def _fetch_dummyjson_catalog(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """抓取 DummyJSON 真实多品类电商商品目录，按跨境大类均衡轮转映射为 8 大类目。"""
    try:
        resp = await client.get(_DUMMYJSON_URL)
        if resp.status_code != 200:
            return []
        products = (resp.json() or {}).get("products") or []
        priority_raw_cats = (
            "home-decoration", "kitchen-accessories", "furniture",
            "mens-watches", "mobile-accessories", "sports-accessories",
            "sunglasses", "smartphones", "laptops", "fragrances", "beauty",
        )
        buckets: dict[str, list[dict[str, Any]]] = {rc: [] for rc in priority_raw_cats}
        for p in products:
            if not isinstance(p, dict):
                continue
            raw_cat = str(p.get("category") or "").strip().lower()
            mapped_cat = _EXTERNAL_CATEGORY_MAP.get(raw_cat)
            if not mapped_cat:
                continue
            title = str(p.get("title") or "").strip()
            thumb = str(p.get("thumbnail") or "").strip()
            if not title or not thumb.startswith(("http://", "https://")):
                continue
            price = float(p.get("price") or 29.99)
            if price < 12.0:
                price = round(price * 2.4 + 9.99, 2)
            rating = float(p.get("rating") or 4.3)
            score = min(97, max(78, int(round(rating * 19.5))))
            item = _build_public_item(
                raw_title=title,
                category=mapped_cat,
                price_usd=price,
                source_name="DummyJSON",
                source_type="dummyjson",
                source_url="https://dummyjson.com/products",
                audience_hint=raw_cat,
                reference_image_url=thumb,
                score=score,
                historical_orders=max(8, int(round(float(p.get("stock") or 20) * 0.6))),
            )
            buckets.setdefault(raw_cat, []).append(item)

        out: list[dict[str, Any]] = []
        max_b = max((len(v) for v in buckets.values()), default=0)
        for idx in range(min(3, max_b)):
            for rc in priority_raw_cats:
                b = buckets.get(rc) or []
                if idx < len(b):
                    out.append(b[idx])
        return out
    except Exception:
        return []


async def _fetch_fakestore_catalog(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """抓取 FakeStoreAPI 公开电商目录。"""
    try:
        resp = await client.get(_FAKESTORE_URL)
        if resp.status_code != 200:
            return []
        items = resp.json()
        if not isinstance(items, list):
            return []
        out: list[dict[str, Any]] = []
        for p in items[:10]:
            if not isinstance(p, dict):
                continue
            raw_cat = str(p.get("category") or "").strip().lower()
            mapped_cat = _EXTERNAL_CATEGORY_MAP.get(raw_cat, "桌面效率")
            title = str(p.get("title") or "").strip()
            if not title:
                continue
            price = float(p.get("price") or 34.99)
            rating = (p.get("rating") or {}).get("rate") or 4.2
            cnt = (p.get("rating") or {}).get("count") or 35
            out.append(
                _build_public_item(
                    raw_title=title[:52],
                    category=mapped_cat,
                    price_usd=max(19.99, price),
                    source_name="FakeStoreAPI",
                    source_type="fakestore",
                    source_url="https://fakestoreapi.com/products",
                    audience_hint=raw_cat,
                    reference_image_url=str(p.get("image") or ""),
                    score=min(96, max(79, int(round(float(rating) * 19.5)))),
                    historical_orders=int(cnt),
                )
            )
        return out
    except Exception:
        return []


async def _fetch_uci_kaggle_retail_dataset(
    client: httpx.AsyncClient,
    max_rows: int = 24000,
) -> dict[str, Any]:
    """流式解析 Kaggle / UCI Online Retail 真实跨国交易 CSV，提取高频商品、国家权重与 30 日节奏分布。"""
    empty = {"items": [], "country_weights": {}, "daily_weights": [], "rows_scanned": 0}
    try:
        sku_stats: dict[str, dict[str, Any]] = {}
        country_rev: dict[str, float] = {}
        hour_buckets: list[int] = [0] * 30
        rows_scanned = 0

        async with client.stream("GET", _UCI_KAGGLE_RETAIL_CSV_URL) as resp:
            if resp.status_code != 200:
                return empty
            header: list[str] | None = None
            async for line in resp.aiter_lines():
                if not line:
                    continue
                if header is None:
                    header = next(csv.reader([line]))
                    continue
                rows_scanned += 1
                if rows_scanned > max_rows:
                    break
                try:
                    parts = next(csv.reader([line]))
                    if len(parts) < 8:
                        continue
                    inv_no, stock_code, desc, qty_s, inv_date, price_s, _, country = parts[:8]
                    if inv_no.startswith("C"):
                        continue
                    qty = int(float(qty_s))
                    unit_p = float(price_s)
                    if qty <= 0 or unit_p <= 0.4 or not desc.strip():
                        continue
                except Exception:
                    continue

                clean_desc = " ".join(desc.strip().split())
                if len(clean_desc) < 5 or "POSTAGE" in clean_desc.upper() or "MANUAL" in clean_desc.upper():
                    continue
                rev_usd = qty * unit_p * 1.28  # GBP 转约美元交易额
                c_name = country.strip() or "United Kingdom"
                country_rev[c_name] = country_rev.get(c_name, 0.0) + rev_usd

                slot_idx = (rows_scanned // max(1, max_rows // 30)) % 30
                hour_buckets[slot_idx] += max(1, min(qty, 25))

                key = stock_code.strip() or clean_desc[:20]
                rec = sku_stats.get(key)
                if rec is None:
                    rec = {
                        "title": clean_desc.title(),
                        "unit_price_usd": unit_p * 1.28,
                        "orders": 0,
                        "units": 0,
                    }
                    sku_stats[key] = rec
                rec["orders"] += 1
                rec["units"] += qty

        ranked = sorted(sku_stats.values(), key=lambda x: (x["orders"], x["units"]), reverse=True)
        items: list[dict[str, Any]] = []
        cat_counts: dict[str, int] = {}
        for rec in ranked:
            cat = _map_uci_title_category(rec["title"])
            if cat_counts.get(cat, 0) >= 3:
                continue
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
            # 零售对标单价（把批发/小件基价换算到跨境 DTC 客单区间 $19.99-$69.99）
            base_u = float(rec["unit_price_usd"])
            retail_u = round(max(19.99, min(69.99, base_u * 3.8 if base_u < 12 else base_u * 2.1)), 2)
            items.append(
                _build_public_item(
                    raw_title=rec["title"][:56],
                    category=cat,
                    price_usd=retail_u,
                    source_name="UCI/Kaggle Online Retail",
                    source_type="kaggle_uci",
                    source_url="https://archive.ics.uci.edu/dataset/352/online+retail",
                    audience_hint="欧美跨国零售",
                    score=min(96, 82 + min(14, rec["orders"] // 12)),
                    historical_orders=rec["orders"],
                )
            )
            if len(items) >= 14:
                break

        total_c = sum(country_rev.values()) or 1.0
        top_countries = sorted(country_rev.items(), key=lambda kv: kv[1], reverse=True)[:8]
        country_weights = {k: round(v / total_c, 4) for k, v in top_countries}

        mean_b = (sum(hour_buckets) / len(hour_buckets)) if any(hour_buckets) else 1.0
        daily_weights = [
            round(max(0.55, min(1.85, (b / max(1.0, mean_b)) * (0.82 + 0.014 * i))), 3)
            for i, b in enumerate(hour_buckets)
        ]
        return {
            "items": items,
            "country_weights": country_weights,
            "daily_weights": daily_weights,
            "rows_scanned": rows_scanned,
        }
    except Exception:
        return empty


def load_public_crossborder_dataset() -> dict[str, Any]:
    """读取本地清洗落盘的公开跨境电商数据集快照（离线/测试零阻塞瞬时加载）。"""
    if PUBLIC_DATASET_PATH.is_file():
        try:
            data = json.loads(PUBLIC_DATASET_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("products"), list) and data["products"]:
                return data
        except Exception:
            pass
    # 无本地快照时的内置精简兜底，确保纯离线环境也可稳定运行
    fallback_products = generate_sim_candidates(niche="", count=12, offset=0, seed=2026)
    return {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "sources": [{"name": "内置精选对标库", "count": len(fallback_products)}],
        "products": fallback_products,
        "country_weights": {
            "United Kingdom": 0.42,
            "Germany": 0.18,
            "France": 0.12,
            "United States": 0.14,
            "Australia": 0.08,
            "Japan": 0.06,
        },
        "daily_weights": [round(0.8 + 0.015 * i, 3) for i in range(30)],
    }


async def _cache_items_real_images(
    client: httpx.AsyncClient,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """并发下载所有真实商品原图至本地缓存，仅保留实拍图下载成功的有效候选品。"""
    base_root = Path(__file__).resolve().parent.parent
    PUBLIC_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(8)

    async def _one(it: dict[str, Any]) -> dict[str, Any] | None:
        url = str(it.get("reference_image_url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return None
        sig = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
        save_path = PUBLIC_IMAGES_DIR / f"{sig}.jpg"
        async with sem:
            ok = await download_real_product_image(client, url, save_path)
        if not ok:
            return None
        enriched = dict(it)
        try:
            enriched["local_image_path"] = save_path.relative_to(base_root).as_posix()
        except ValueError:
            enriched["local_image_path"] = str(save_path)
        return enriched

    results = await asyncio.gather(*(_one(x) for x in items))
    return [x for x in results if x is not None]


async def sync_public_crossborder_dataset_async(timeout_sec: float = 20.0) -> dict[str, Any]:
    """并发抓取公开 Shopify 独立站 + DummyJSON + FakeStoreAPI 真图目录并融合 UCI/Kaggle 真实跨国交易节奏。"""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_sec, connect=min(5.0, timeout_sec)),
        follow_redirects=True,
        headers={"User-Agent": "EcomAIFlow/2.0 (Crossborder Research Dataset)"},
    ) as client:
        shopify_coros = [_fetch_one_shopify_json(client, u, c, sname) for u, c, sname in _PUBLIC_SHOPIFY_ENDPOINTS]
        uci_res, dj_raw, fs_raw, *sh_batches = await asyncio.gather(
            _fetch_uci_kaggle_retail_dataset(client),
            _fetch_dummyjson_catalog(client),
            _fetch_fakestore_catalog(client),
            *shopify_coros,
        )

        # 各独立站按店铺轮转交错排列，优先保留器具/实物耐用品，防止同品牌同品类扎堆
        def _hardware_rank(item: dict[str, Any]) -> tuple[int, str]:
            en_low = str(item.get("title_en") or "").lower()
            is_consumable = any(w in en_low for w in ("blend", "filter", "roast", "washed", "matcha", "coffee", "soap", "sample"))
            return (1 if is_consumable else 0, en_low)

        sh_sorted_batches = [sorted(b, key=_hardware_rank) for b in sh_batches if b]
        sh_raw: list[dict[str, Any]] = []
        sh_max = max((len(b) for b in sh_sorted_batches), default=0)
        for idx in range(sh_max):
            for b in sh_sorted_batches:
                if idx < len(b):
                    sh_raw.append(b[idx])

        # 严格过滤并并发落盘真实实拍图（UCI/Kaggle 仅用于跨国国家与 30 天交易曲线权重）
        sh_res, dj_res, fs_res = await asyncio.gather(
            _cache_items_real_images(client, sh_raw),
            _cache_items_real_images(client, dj_raw),
            _cache_items_real_images(client, fs_raw),
        )

    combined: list[dict[str, Any]] = []
    # 按品类轮转 + 多源交错混排，保证前 16 款同时覆盖高潜力品类与真实多源图库且中文名唯一
    max_len = max(len(sh_res), len(dj_res), len(fs_res), 0)
    seen_titles: set[str] = set()
    seen_zh: set[str] = set()
    for i in range(max_len):
        for bucket in (sh_res, dj_res, fs_res):
            if i < len(bucket):
                it = bucket[i]
                t_key = str(it.get("title_en") or it.get("title") or "").strip().lower()
                zh_key = str(it.get("title_zh") or it.get("title") or "").strip()
                if t_key and t_key not in seen_titles and zh_key and zh_key not in seen_zh:
                    seen_titles.add(t_key)
                    seen_zh.add(zh_key)
                    combined.append(it)

    if not combined:
        return load_public_crossborder_dataset()

    rows_scanned = int(uci_res.get("rows_scanned") or 0)
    payload = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "rows_scanned": rows_scanned,
        "sources": [
            {"name": "Shopify 公开独立站品牌库", "count": len(sh_res), "type": "shopify_public"},
            {"name": "DummyJSON", "count": len(dj_res), "type": "dummyjson"},
            {"name": "FakeStoreAPI", "count": len(fs_res), "type": "fakestore"},
            {"name": "UCI/Kaggle Online Retail (交易节奏与国家权重)", "count": rows_scanned, "type": "kaggle_uci_weights"},
        ],
        "country_weights": uci_res.get("country_weights") or {
            "United Kingdom": 0.45,
            "Germany": 0.16,
            "France": 0.13,
            "United States": 0.14,
            "Australia": 0.06,
            "Japan": 0.06,
        },
        "daily_weights": uci_res.get("daily_weights") or [round(0.8 + 0.015 * i, 3) for i in range(30)],
        "products": combined,
    }
    PUBLIC_DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_DATASET_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def sync_public_crossborder_dataset(timeout_sec: float = 20.0) -> dict[str, Any]:
    """同步包装函数：拉取并落盘真实公开跨境数据集快照。"""
    try:
        asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, sync_public_crossborder_dataset_async(timeout_sec=timeout_sec)).result(
                timeout=timeout_sec + 8.0
            )
    except RuntimeError:
        return asyncio.run(sync_public_crossborder_dataset_async(timeout_sec=timeout_sec))


def _read_market_cache(cache_key: str, db_path: str | None = None) -> list[dict[str, Any]] | None:
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    row = get_conn(resolved).execute(
        "SELECT payload_json, fetched_at, ttl_sec FROM market_cache WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()
    if not row:
        return None
    if (time.time() - float(row["fetched_at"])) > float(row["ttl_sec"] or 21600):
        return None
    try:
        items = json.loads(row["payload_json"])
        return items if isinstance(items, list) else None
    except Exception:
        return None


def _write_market_cache(
    cache_key: str,
    source_type: str,
    category: str,
    items: list[dict[str, Any]],
    ttl_sec: int = 21600,
    db_path: str | None = None,
) -> None:
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    with db_transaction(resolved) as conn:
        conn.execute(
            """
            INSERT INTO market_cache (cache_key, source_type, category, payload_json, fetched_at, ttl_sec)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                source_type=excluded.source_type,
                payload_json=excluded.payload_json,
                fetched_at=excluded.fetched_at,
                ttl_sec=excluded.ttl_sec
            """,
            (cache_key, source_type, category, json.dumps(items, ensure_ascii=False), time.time(), int(ttl_sec)),
        )


async def fetch_public_shopify_catalog_async(
    niche: str = "",
    limit: int = 12,
    timeout_sec: float = 3.0,
    db_path: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """异步并发爬取公开免登海外品牌与多源公开商品目录并写 TTL 缓存。"""
    cache_key = f"shopify_public:{(niche or 'all').strip().lower()}"
    cached = _read_market_cache(cache_key, db_path=db_path)
    if cached:
        return cached[:limit], "live_cached"

    targets = [
        (url, cat, sname)
        for url, cat, sname in _PUBLIC_SHOPIFY_ENDPOINTS
        if not niche or (niche in cat) or any(k in niche for k in cat[:2])
    ] or list(_PUBLIC_SHOPIFY_ENDPOINTS)

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_sec, connect=min(2.0, timeout_sec)),
            follow_redirects=True,
            headers={"User-Agent": "EcomAIFlow/2.0 (Public Catalog Research)"},
        ) as client:
            batches = await asyncio.gather(
                _fetch_dummyjson_catalog(client),
                _fetch_fakestore_catalog(client),
                *(_fetch_one_shopify_json(client, u, c, sname) for u, c, sname in targets),
            )
    except Exception:
        return [], "offline"

    merged: list[dict[str, Any]] = []
    for batch in batches:
        merged.extend(batch)
    if niche:
        filtered = [x for x in merged if niche in str(x.get("category") or "") or niche.lower() in str(x.get("title") or "").lower()]
        if filtered:
            merged = filtered
    if merged:
        _write_market_cache(cache_key, "live_web", niche or "综合", merged, db_path=db_path)
        return merged[:limit], "live_fetched"
    return [], "fallback"


def fetch_hybrid_sourcing_candidates(
    niche: str = "",
    count: int = 6,
    allow_live: bool = True,
    timeout_sec: float = 2.8,
    db_path: str | None = None,
) -> dict[str, Any]:
    """混合双模选品：优先查缓存与免登公开站，不足或离线时以高保真仿真无缝补齐。"""
    target_cnt = max(1, min(int(count), 100))
    force_off = is_offline_demo_mode() or os.environ.get("ECOM_FORCE_MOCK", "").strip().lower() in {"1", "true", "yes", "on"}

    live_items: list[dict[str, Any]] = []
    live_mode = "offline"

    if allow_live and not force_off:
        try:
            try:
                asyncio.get_running_loop()
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=1) as pool:
                    live_items, live_mode = pool.submit(
                        asyncio.run,
                        fetch_public_shopify_catalog_async(niche=niche, limit=target_cnt, timeout_sec=timeout_sec, db_path=db_path),
                    ).result(timeout=timeout_sec + 2.0)
            except RuntimeError:
                live_items, live_mode = asyncio.run(
                    fetch_public_shopify_catalog_async(niche=niche, limit=target_cnt, timeout_sec=timeout_sec, db_path=db_path)
                )
        except Exception:
            live_items = []
            live_mode = "fallback"

    need_sim = max(0, target_cnt - len(live_items))
    sim_items = generate_sim_candidates(niche=niche, count=need_sim, offset=len(live_items)) if need_sim > 0 else []
    combined = (live_items + sim_items)[:target_cnt]
    return {
        "items": combined,
        "source_stats": {
            "total": len(combined),
            "live_count": len(live_items),
            "sim_count": len(sim_items),
            "live_mode": live_mode,
        },
    }


def _load_font(size: int) -> Any:
    candidates = (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_studio_product_image(
    save_path: Path,
    title: str,
    category: str = "智能家居",
    price_usd: float = 49.9,
    variant_idx: int = 0,
) -> Path:
    """零费用高保真影棚级商拍 PNG 主图合成器（支持差异化构图与中英清晰排版）。"""
    save_path.parent.mkdir(parents=True, exist_ok=True)
    tpl = CATEGORY_TEMPLATES.get(category) or list(CATEGORY_TEMPLATES.values())[variant_idx % len(CATEGORY_TEMPLATES)]
    bg_base, ink_dark, accent = tpl["palette"]

    # 多套配色变体提升同款多图区分度
    if variant_idx % 3 == 1:
        bg_base = (max(210, bg_base[0] - 12), max(210, bg_base[1] - 8), max(210, bg_base[2] - 4))
    elif variant_idx % 3 == 2:
        bg_base = (min(250, bg_base[0] + 6), min(250, bg_base[1] + 5), min(250, bg_base[2] + 3))

    w, h = 800, 800
    # 径向渐层影棚背景（numpy 向量化合成 < 10 ms）
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.sqrt(((xx - w * 0.5) / (w * 0.65)) ** 2 + ((yy - h * 0.44) / (h * 0.65)) ** 2)
    glow = np.clip(1.0 - dist, 0.0, 1.0)
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    for c in range(3):
        center_c = min(255, bg_base[c] + 18)
        edge_c = max(180, bg_base[c] - 18)
        arr[:, :, c] = np.clip(edge_c + glow * (center_c - edge_c), 0, 255).astype(np.uint8)

    img = Image.fromarray(arr, mode="RGB")
    draw = ImageDraw.Draw(img)

    # 影棚台面地平线与底部柔影
    draw.rectangle([0, 560, w, h], fill=(max(185, bg_base[0] - 16), max(185, bg_base[1] - 16), max(185, bg_base[2] - 16)))
    draw.ellipse([210, 525, 590, 595], fill=(max(145, bg_base[0] - 46), max(145, bg_base[1] - 46), max(145, bg_base[2] - 46)))

    # 中心高级工业产品几何轮廓（不同视角呈现正面/45度微转）
    shift_x = (variant_idx % 3 - 1) * 18
    # 底座
    draw.rounded_rectangle([265 + shift_x, 470, 535 + shift_x, 565], radius=22, fill=ink_dark)
    # 主体圆柱/立柱
    draw.rounded_rectangle([295 + shift_x, 220, 505 + shift_x, 495], radius=48, fill=(252, 252, 252), outline=ink_dark, width=4)
    # 金属装饰腰线与光晕球芯
    draw.rounded_rectangle([320 + shift_x, 250, 480 + shift_x, 385], radius=34, fill=accent)
    draw.ellipse([362 + shift_x, 275, 438 + shift_x, 351], fill=(255, 248, 232))
    # 右上高光镜面条
    draw.rounded_rectangle([465 + shift_x, 260, 482 + shift_x, 445], radius=8, fill=(235, 240, 245))

    # 顶部品牌与视角标
    f_badge = _load_font(20)
    f_title = _load_font(30)
    f_sub = _load_font(20)
    scene_tags = ("主图标准视角", "45° 质感特写", "桌面氛围场景", "微距工艺细节")
    draw.rounded_rectangle([48, 44, 240, 82], radius=16, fill=ink_dark)
    draw.text((66, 51), "NOVA STUDIO", fill=(255, 255, 255), font=f_badge)
    draw.text((590, 52), scene_tags[variant_idx % len(scene_tags)], fill=ink_dark, font=f_sub)

    # 底部产品信息卡
    draw.rounded_rectangle([52, 622, 748, 748], radius=18, fill=(255, 255, 255), outline=(222, 226, 232), width=2)
    short_title = (title[:22] + "...") if len(title) > 22 else title
    draw.text((80, 646), short_title or "精品跨境选品", fill=ink_dark, font=f_title)
    draw.text((80, 696), f"{category} · 建议零售价 ${price_usd:.2f} · Studio 质感主图", fill=(100, 112, 128), font=f_sub)

    img.save(save_path, format="PNG")
    return save_path


def render_kenburns_promo_video(
    source_image_path: Path | None,
    output_mp4_path: Path,
    title: str = "",
    ratio: str = "16:9",
    duration_sec: float = 2.0,
    fps: int = 12,
) -> bool:
    """零费用合成可播放的 H.264 MP4 商品短视频（围绕首帧主图执行平滑 Ken Burns 推进动效）。"""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False

    dims_map = {
        "16:9": (640, 360),
        "9:16": (360, 640),
        "1:1": (480, 480),
        "4:3": (640, 480),
        "3:4": (480, 640),
    }
    target_w, target_h = dims_map.get((ratio or "16:9").strip(), (640, 360))

    if source_image_path and Path(source_image_path).is_file():
        base_img = Image.open(source_image_path).convert("RGB")
    else:
        tmp_img = output_mp4_path.with_suffix(".tmp_frame.png")
        render_studio_product_image(tmp_img, title=title or "精选爆品", variant_idx=0)
        base_img = Image.open(tmp_img).convert("RGB")
        try:
            tmp_img.unlink(missing_ok=True)
        except OSError:
            pass

    # 先适配铺满基础放大画布，避免缩放采样反复重建大幅图像
    sw, sh = base_img.size
    scale_base = max((target_w * 1.2) / sw, (target_h * 1.2) / sh)
    canvas = base_img.resize((int(sw * scale_base), int(sh * scale_base)), Image.Resampling.BILINEAR)
    cw, ch = canvas.size

    total_frames = max(12, int(duration_sec * fps))
    output_mp4_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{target_w}x{target_h}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_mp4_path),
    ]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        for idx in range(total_frames):
            prog = idx / max(total_frames - 1, 1)
            zoom = 1.0 + 0.14 * prog
            crop_w = min(cw, target_w / zoom * (cw / target_w) * 0.85)
            crop_h = crop_w * (target_h / target_w)
            if crop_h > ch:
                crop_h = float(ch)
                crop_w = crop_h * (target_w / target_h)
            cx = cw * (0.48 + 0.04 * prog)
            cy = ch * (0.48 + 0.02 * prog)
            box = (
                max(0.0, cx - crop_w / 2.0),
                max(0.0, cy - crop_h / 2.0),
                min(float(cw), cx + crop_w / 2.0),
                min(float(ch), cy + crop_h / 2.0),
            )
            frame = canvas.crop(box).resize((target_w, target_h), Image.Resampling.BILINEAR)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        ret = proc.wait(timeout=15)
        return ret == 0 and output_mp4_path.is_file() and output_mp4_path.stat().st_size > 1024
    except Exception:
        return False
