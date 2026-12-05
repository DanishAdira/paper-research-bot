"""
EDINET業種コード（33業種）→ 就活フレームワーク業界タグへのマッピング
"""

INDUSTRY_MAPPING = {
    # 金融
    "銀行業": "finance",
    "証券、商品先物取引業": "finance",
    "保険業": "finance",
    "その他金融業": "finance",

    # 情報・通信
    # IT/通信/メディアが混在するため、細分化は今後の課題。
    # 現在は import_edinet.py と Lambda の INDUSTRY_TAG に合わせている
    "情報・通信業": "information_communication",

    # 物流
    "陸運業": "logistics",
    "海運業": "logistics",
    "空運業": "logistics",
    "倉庫・運輸関連業": "logistics",

    # 建設
    "建設業": "construction",

    # 小売
    "小売業": "retail",

    # 電機・機械
    "電気機器": "electronics",
    "機械": "machinery",
    "精密機器": "electronics",

    # 自動車・モビリティ
    "輸送用機器": "automotive",

    # 商社
    "卸売業": "trading",

    # 不動産
    "不動産業": "real_estate",

    # 素材・化学
    "化学": "materials",
    "鉄鋼": "materials",
    "非鉄金属": "materials",
    "ガラス・土石製品": "materials",
    "金属製品": "materials",
    "パルプ・紙": "materials",
    "繊維製品": "materials",
    "ゴム製品": "materials",

    # 医療・ヘルスケア
    "医薬品": "healthcare",

    # 食品
    "食料品": "food",
    "水産・農林業": "primary_industry",

    # エネルギー・インフラ
    "石油・石炭製品": "energy",
    "電気・ガス業": "infrastructure",
    "鉱業": "energy",

    # サービス業
    "サービス業": "service",  # 幅広いので後段で細分化

    # その他製造
    "その他製品": "other_manufacturing",
}