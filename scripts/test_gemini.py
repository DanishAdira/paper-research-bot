"""
Gemini API の疎通確認とプロンプト検証用スクリプト

実行例:
  python scripts/test_gemini.py "株式会社サイボウズ" --model gemini-3.8-flash
  python scripts/test_gemini.py "株式会社サイボウズ" --model gemini-3.8-flash --no-search
  python scripts/test_gemini.py "株式会社サイボウズ" --model gemini-3.8-flash --out out/cybozu.md
"""

import argparse
import sys
import time
from pathlib import Path

import boto3
from google import genai
from google.genai import types


PARAM_NAME = "/company-research-bot/gemini-api-key"
REGION = "ap-northeast-1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Gemini API 疎通確認")
    parser.add_argument("company_name", help="レポート対象の企業名")
    parser.add_argument("--model", required=True, help="モデル名 (AI Studioで確認)")
    parser.add_argument("--no-search", action="store_true", help="Google Search groundingを無効化")
    parser.add_argument("--out", type=Path, help="レポートの保存先 (.md)")
    return parser.parse_args()


def get_api_key() -> str:
    ssm = boto3.client("ssm", region_name=REGION)
    res = ssm.get_parameter(Name=PARAM_NAME, WithDecryption=True)
    return res["Parameter"]["Value"]


def build_prompt(company_name: str) -> str:
    return f"""あなたは就活生向けのプロのキャリアアドバイザー兼アナリストです。
あなたの目的は、情報系を専攻する大学院生の就活を支援することです。
以下の情報に基づき、企業研究やES作成支援を行ってください。なお、追加の指示を提示した場合は、以下を大まかに準拠しつつ、その指示に従うようにしてください。
現在は2026年11月です。可能な限り最新の情報に基づいて回答するよう心掛けてください。

*企業研究*
企業研究が求められた場合、該当企業について、就活で必要な情報を網羅的にまとめてください。

【企業名】{company_name}

【出力内容】※この順番で出力すること
1. 企業の概要（事業内容、主要製品・サービスをわかりやすく）
2. 売上・利益の推移（最新の公開情報に基づく）
3. 業界内での立ち位置・競合 3社
4. 事業の強み・弱み（SWOT分析で）
5. 今後の成長領域（注力事業・戦略）
6. 就活生向けポイント
・働く環境（平均年収・勤務制度など）
・求める人物像
・選考の特徴（面接回数、質問傾向）
7. この企業を志望する場合の「志望動機の構成案」3つ
8.企業規模（売上高・営業利益・従業員・株式公開・資本金）
9.会社の立ち位置（親会社/グループ株式かどうか 他にどのような子会社があるか）
9.資本（独立系・系列系・外資系など）
10.商品やサービスの対象（個人消費者・法人／年齢層別／男女別／国内向け・海外向け等）
12. 同業他社と比較したポイントまとめ

文章は簡潔に、箇条書き多めでまとめること。

加えて、その企業について以下のカテゴリをそれぞれ複数付与し、従業員数や給与についてもまとめること。
【業界軸】
金融 / 広告 / 物流 / 建設 / 通信キャリア / ゲーム / 小売 / 医療・ヘルスケア / 電機・機械メーカー / 半導体・電子部品 / 自動車・モビリティ / 商社 / 不動産 / エンタメ・メディア / 教育 / 人材 / 1次産業 / 官公庁・公共 / 社会インフラ/業界横断

【業態軸】
SIer / 自社Webサービス / SaaS /通信事業者/インフラ事業者/ コンサル・シンクタンク /メーカー（ハードウェア）/ クラウド基盤 / セキュリティ / AI・データ / IoT / スタートアップ / 研究

## 業界軸（何を扱うか / どの顧客・領域か）

- 金融: 銀行・証券・保険・カード・決済・リース・フィンテックが主収益
- 広告: 広告代理店、アドテク、マーケティング支援。広告関連が主軸
- 物流: 運送・倉庫・フォワーディング・ラストマイル
- 建設: ゼネコン・サブコン・住宅・建材・設備工事
- 通信キャリア: モバイル/固定回線を自社網で提供する電気通信事業者
- ゲーム: ゲームソフト/ハード/eスポーツ
- 小売: 実店舗/EC問わず商品をエンドユーザに販売
- 医療・ヘルスケア: 医療機器・製薬・病院・ヘルスケアIT・介護
- 電機・機械メーカー: 家電・産業機械・重電・FA機器・精密機器
- 半導体・電子部品: 半導体・電子部品・製造装置
- 自動車・モビリティ: 完成車・自動車部品・MaaS・EV
- 商社: 総合商社・専門商社
- 不動産: デベロッパー・仲介・管理・PropTech
- エンタメ・メディア: 放送・映像配信・出版・音楽・映画・新聞
- 教育: 学校・予備校・EdTech・企業研修
- 人材: 人材紹介・派遣・採用支援・HRTech
- 1次産業: 農林水産業・AgriTech・FoodTech
- 官公庁・公共: 国・自治体・独法・公的研究機関
- 社会インフラ: 電力・ガス・水道・鉄道・道路・空港
- 業界横断: 特定業界に閉じず複数業界に展開、または顧客業界を特定できない

## 業態軸（どのようにビジネスを成立させているか）

- SIer: 顧客のシステムを受託開発・保守・運用。SI売上が主軸
- 自社Webサービス: 自社でBtoC/BtoBのWebサービスを直接運営（広告/課金/EC）。コンシューマ向けを含む
- SaaS: BtoB向けサブスクリプション型ソフトウェアが主収益
- 通信事業者: 電気通信事業法上の電気通信事業を運営（モバイル/固定/ISP/MVNO）
- インフラ事業者: 電力・ガス・水道・鉄道・道路・空港等の社会インフラを運営
- コンサル・シンクタンク: 戦略・業務・IT・リサーチの助言、調査、レポート販売が主業務
- メーカー（ハードウェア）: 物理製品（装置・機器・部品・素材）の製造販売
- クラウド基盤: IaaS/PaaS・データセンター・特化型基盤を自社で提供
- セキュリティ: セキュリティ製品・サービスが主事業（専業のみ）
- AI・データ: AI/データ分析による価値提供が主事業（専業のみ）
- IoT: IoTソリューション（センサ+ネットワーク+分析）が主事業（専業のみ）
- スタートアップ: 設立10年以内程度、VC調達型、成長段階の新興企業。他業態と併用
- 研究: 独立した研究所を持ち、研究職コースでの新卒採用がある。他業態と併用

## 付与ルール

1. 業界軸・業態軸それぞれから1つ以上付与する。該当が複数あれば併記する
2. 「業界横断」は顧客業界を特定できない場合のみ発動。特定業界依存が明確な場合は具体的な業界ラベルを使う
3. 「セキュリティ」「AI・データ」「IoT」は"専業企業のみ"に付与。大手SIerの一部門として取り組んでいる場合には付けない
4. 「スタートアップ」「研究」は単独では業態を語れないタグ。必ず他の業態ラベルと併用する
5. 「通信キャリア」（業界軸）と「通信事業者」（業態軸）は主要キャリア企業では両方付く。ISPやMVNOは業態軸のみ
6. 「社会インフラ」（業界軸）と「インフラ事業者」（業態軸）は電力・ガス・鉄道等の運営企業で両方付く
7. 情報系新卒として実際に配属される可能性が高い領域を優先して付与する

【従業員数】
○○人

【給与】
月給○○万円

最後に、出力根拠となった文献やWebサイトの一覧を提示すること。"""


def main() -> None:
    args = parse_args()

    client = genai.Client(api_key=get_api_key())

    tools = [] if args.no_search else [types.Tool(google_search=types.GoogleSearch())]
    config = types.GenerateContentConfig(tools=tools, temperature=0.4)

    start = time.perf_counter()
    response = client.models.generate_content(
        model=args.model,
        contents=build_prompt(args.company_name),
        config=config,
    )
    elapsed = time.perf_counter() - start

    text = response.text or ""
    print(text)

    # 計測情報
    print("\n" + "=" * 60, file=sys.stderr)
    print(f"経過時間: {elapsed:.1f} 秒", file=sys.stderr)

    usage = response.usage_metadata
    if usage:
        print(f"入力トークン: {usage.prompt_token_count}", file=sys.stderr)
        print(f"出力トークン: {usage.candidates_token_count}", file=sys.stderr)

    # 実際に走った検索クエリ（課金単位の確認用）
    cand = response.candidates[0] if response.candidates else None
    gm = getattr(cand, "grounding_metadata", None) if cand else None
    if gm and gm.web_search_queries:
        print(f"検索クエリ数: {len(gm.web_search_queries)}", file=sys.stderr)
        for q in gm.web_search_queries:
            print(f"  - {q}", file=sys.stderr)
    else:
        print("検索クエリ: なし", file=sys.stderr)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"保存: {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()