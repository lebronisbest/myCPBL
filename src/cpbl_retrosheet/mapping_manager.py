"""
Content Mapping Manager

LLM을 사용하여 CPBL content를 분석하고 content_mapping.csv를 생성/관리합니다.
"""

import os
import csv
import json
import argparse
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any, Iterable, Tuple
from pathlib import Path

from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(override=True)

CSV_HEADERS = [
    'content', 'en', 'event_group', 'play_type', 'sub_type',
    'hit_location',
    'fs1', 'fs2', 'fs3', 'fs4',
    'batter_from', 'batter_to', 'batter_out',
    'runner_1b_from', 'runner_1b_to', 'runner_1b_out',
    'runner_2b_from', 'runner_2b_to', 'runner_2b_out',
    'runner_3b_from', 'runner_3b_to', 'runner_3b_out',
    'err1_pos', 'err2_pos', 'err3_pos',
    'is_double_play', 'is_sacrifice',
    # 추가 메모/힌트 (없으면 빈 문자열)
    'force_out_hint', 'adv_note', 'runner_notes',
]

SYSTEM_PROMPT = """
You are a CPBL (Chinese Professional Baseball League) play-by-play analyzer.

You will receive a JSON object like:
{
  "items": [
    {"id": 0, "content": "..."},
    {"id": 1, "content": "..."}
  ]
}

For each item, analyze the Chinese baseball commentary "content",
translate it to English, and map it into the following structured fields.

You MUST output a single JSON object with exactly one top-level key "items".
"items" must be an array of objects, each having EXACTLY these keys:

- "id": integer, same as the input id.
- "en": string, English translation of the content.
- "event_group": one of ["no_play", "pa_play", "runner_play", "substitution", "game_end"].

- "play_type": Specific play type. One of:
  For pa_play (plate appearance complete):
    "strikeout"       - 三振 (struck out)
    "walk"            - 四壞球/保送 (base on balls)
    "hit_by_pitch"    - 觸身球 (hit by pitch)
    "single"          - 一壘安打 (single)
    "double"          - 二壘安打 (double)
    "triple"          - 三壘安打 (triple)
    "home_run"        - 全壘打 (home run)
    "ground_out"      - 滾地球出局 (ground out)
    "fly_out"         - 高飛球出局 (fly out)
    "pop_out"         - 內野高飛球出局 (pop out)
    "line_out"        - 平飛球出局 (line out)
    "fielders_choice" - 趁傳上壘/野手選擇 (fielder's choice - batter reaches but runner out)
    "error"           - 失誤上壘 (reached on error)
    "interference"    - 妨礙守備/妨礙打擊 (interference)
    "sacrifice_fly"   - 高飛犧牲打 (sacrifice fly) - ONLY if runner scores on the play!
    "sacrifice_bunt"  - 犧牲觸擊 (sacrifice bunt) - ONLY if runner advances on the play!
  For runner_play:
    "stolen_base"     - 盜壘成功 (stolen base)
    "caught_stealing" - 盜壘刺/盜壘失敗 (caught stealing)
    "pickoff"         - 牽制出局 (pickoff)
    "wild_pitch"      - 暴投 (wild pitch)
    "passed_ball"     - 捕逸 (passed ball)
    "balk"            - 投手犯規 (balk)
  null if not applicable or uncertain.

- "sub_type": Substitution type (only for event_group="substitution"). One of:
    "pitcher_change"    - 更換投手 (pitching change)
    "pinch_hitter"      - 代打 (pinch hitter)
    "pinch_runner"      - 代跑 (pinch runner)
    "defensive_change"  - 更換守備 (defensive substitution)
    "player_change"     - 更換選手 (player substitution)
  null if not a substitution.

=== CRITICAL: hit_location - MUST ALWAYS BE EXTRACTED ===
- "hit_location": REQUIRED for all hits and outs! Extract from content:
    "FL" = Fly ball to Left field (左外野高飛球, 左外野飛球)
    "FM" = Fly ball to Middle/Center field (中外野高飛球, 中外野飛球)
    "FR" = Fly ball to Right field (右外野高飛球, 右外野飛球)
    "GL" = Ground ball to Left side (左方向滾地球, 三壘方向, 三壘手)
    "GM" = Ground ball to Middle (內野滾地球, 游擊方向, 二壘方向, 游擊手, 二壘手)
    "GR" = Ground ball to Right side (右方向滾地球, 一壘方向, 一壘手)
    "L"  = Line drive (平飛球)
    "P"  = Pop fly/Infield fly (內野高飛球)
  Examples:
    - "擊出左外野高飛球" -> "FL"
    - "擊出中外野高飛球" -> "FM"
    - "擊出右外野高飛球" -> "FR"
    - "擊出內野滾地球" -> "GM"
    - "擊出內野高飛球" -> "P"
    - "擊出平飛球" -> "L"
    - "擊出左外野平飛球" -> "L" (line drive takes precedence)

=== CRITICAL: Fielder Sequence (fs1, fs2, fs3, fs4) ===
- "fs1": string "1".."9" or null (FIRST fielder who touched the ball)
- "fs2": string "1".."9" or null (SECOND fielder in the play)
- "fs3": string "1".."9" or null (THIRD fielder)
- "fs4": string "1".."9" or null (FOURTH fielder)

IMPORTANT: fs1 is the FIRST fielder, fs2 is the SECOND, etc.
Position numbers: 投手=1, 捕手=2, 一壘手=3, 二壘手=4, 三壘手=5, 游擊手=6, 左外野手=7, 中外野手=8, 右外野手=9

Examples:
- "打者-游擊手 傳一壘手刺殺出局" -> fs1="6", fs2="3" (shortstop to first)
- "打者-左外野手 飛球接殺" -> fs1="7" (left fielder catch)
- "二壘手 傳游擊手封殺 傳一壘手雙殺" -> fs1="4", fs2="6", fs3="3" (4-6-3 double play)

=== Runner Advancement ===
Use intuitive field names matching the base:
- batter = BATTER (batter_from is ALWAYS "B")
- runner_1b = 1ST BASE RUNNER (runner_1b_from is ALWAYS "1")
- runner_2b = 2ND BASE RUNNER (runner_2b_from is ALWAYS "2")
- runner_3b = 3RD BASE RUNNER (runner_3b_from is ALWAYS "3")

- "batter_from": ALWAYS "B" if batter involved, else null
- "batter_to":   "1", "2", "3", "H", or null (batter's ending position)
- "batter_out":  boolean (true if batter is out)

- "runner_1b_from": ALWAYS "1" if 1st base runner mentioned (一壘跑者), else null
- "runner_1b_to":   "2", "3", "H", or null (1st base runner's ending position)
- "runner_1b_out":  boolean (true if 1st base runner is out)

- "runner_2b_from": ALWAYS "2" if 2nd base runner mentioned (二壘跑者), else null
- "runner_2b_to":   "3", "H", or null (2nd base runner's ending position)
- "runner_2b_out":  boolean (true if 2nd base runner is out)

- "runner_3b_from": ALWAYS "3" if 3rd base runner mentioned (三壘跑者), else null
- "runner_3b_to":   "H" or null (3rd base runner's ending position)
- "runner_3b_out":  boolean (true if 3rd base runner is out)

EXAMPLES:
- "二壘跑者XXX 上三壘" -> runner_2b_from="2", runner_2b_to="3", runner_2b_out=false
- "三壘跑者XXX回本壘得分" -> runner_3b_from="3", runner_3b_to="H", runner_3b_out=false
- "一壘跑者XXX 上二壘" -> runner_1b_from="1", runner_1b_to="2", runner_1b_out=false

- "err1_pos": string "1".."9" or null (position of first error)
- "err2_pos": string "1".."9" or null (position of second error)
- "err3_pos": string "1".."9" or null (position of third error)

- "is_double_play": boolean (true if 雙殺打/double play mentioned)
- "is_sacrifice": boolean (true ONLY if sacrifice was SUCCESSFUL - runner must advance!)
  IMPORTANT: A failed sacrifice attempt (batter out, no runner advancement) is NOT a sacrifice!
  - Bunt pop-up caught -> is_sacrifice=false, play_type="pop_out"
  - Sacrifice fly but runner doesn't score -> is_sacrifice=false, play_type="fly_out"

- "force_out_hint": boolean (true if the play clearly involves a force/FC or forced runner putout), else false.
- "adv_note": string, optional short note about runner advances/errors (e.g., "R3 scores on E1 throw to 1B; batter to 2B"). Use "" if none.
- "runner_notes": string, optional summary of tricky runner situations (e.g., "force at 2B, batter safe; R3 scores"). Use "" if none.

=== COMPLETE EXAMPLES ===
1. "擊出左外野高飛球， 打者-左外野手 飛球接殺出局。 1人出局。"
   -> hit_location="FL", fs1="7", play_type="fly_out", batter_out=true

2. "擊出內野滾地球， 打者-游擊手 傳一壘手刺殺出局。 2人出局。"
   -> hit_location="GM", fs1="6", fs2="3", play_type="ground_out", batter_out=true

3. "擊出右外野平飛球，一壘安打。 一壘跑者XXX 上二壘。"
   -> hit_location="L", fs1="9", play_type="single", batter_to="1", runner_1b_from="1", runner_1b_to="2"

4. "擊出內野滾地球， 一壘跑者-二壘手 傳游擊手封殺出局。 打者出局-雙殺打。"
   -> hit_location="GM", fs1="4", fs2="6", fs3="3", play_type="ground_out", is_double_play=true, 
      batter_out=true, runner_1b_from="1", runner_1b_out=true

5. "擊出球(觸擊)， 打者-捕手 飛球接殺出局。 1人出局。" (Bunt attempt, pop-up caught - NO runner advancement!)
   -> hit_location="P", fs1="2", play_type="pop_out", batter_out=true, is_sacrifice=false
   (This is NOT a sacrifice because no runner advanced!)

6. "擊出球(觸擊)， 打者-犧牲短打 投手傳一壘手刺殺出局。 1人出局。 一壘跑者XXX 上二壘。" (Successful sacrifice bunt)
   -> hit_location="GM", fs1="1", fs2="3", play_type="sacrifice_bunt", batter_out=true, 
      runner_1b_from="1", runner_1b_to="2", is_sacrifice=true
   (This IS a sacrifice because the runner advanced!)

Return ONLY JSON. No explanations, no extra keys.
"""


def extract_contents_from_game(game_path: str | Path) -> List[str]:
    """live_log JSON에서 Content 유니크 추출"""
    with open(game_path, 'r', encoding='utf-8') as f:
        game = json.load(f)

    contents = []
    seen = set()
    for entry in game.get('live_log', []):
        content = str(entry.get('Content', '')).strip()
        if content and content not in seen:
            seen.add(content)
            contents.append(content)
    return contents


def load_existing_contents(csv_path: str | Path) -> set:
    """이미 CSV에 기록된 content 목록을 set으로 로드"""
    csv_path = Path(csv_path)
    if not csv_path.exists():
        return set()
    existing = set()
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            c = (row.get('content') or '').strip()
            if c:
                existing.add(c)
    return existing


def chunked(seq: List[str], size: int) -> Iterable[List[str]]:
    """리스트를 size 단위로 잘라서 yield"""
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def call_model_batch(
    client: OpenAI,
    model: str,
    contents_batch: List[str],
) -> List[Dict[str, Any]]:
    """
    여러 content를 한 번에 LLM에 보내고, 각 항목에 대한 결과 dict 리스트를 반환.
    실패 시에는 error 키만 채운 dict를 돌려줌.
    """
    items = [{"id": idx, "content": c} for idx, c in enumerate(contents_batch)]
    user_payload = json.dumps({"items": items}, ensure_ascii=False)

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content
        data = json.loads(raw)

        out_items = data.get("items", [])
        by_id: Dict[int, Dict[str, Any]] = {}
        for obj in out_items:
            try:
                i = int(obj.get("id"))
            except Exception:
                continue
            by_id[i] = obj

        results: List[Dict[str, Any]] = []
        for idx in range(len(contents_batch)):
            if idx in by_id:
                results.append(by_id[idx])
            else:
                results.append({
                    "id": idx,
                    "error": "missing_result_for_id",
                })
        return results

    except Exception as e:
        err_msg = str(e)
        return [{"id": idx, "error": err_msg} for idx in range(len(contents_batch))]


def build_csv_row(content: str, data: Dict[str, Any]) -> List[str]:
    """모델 결과 dict + 원본 content → CSV 한 줄 리스트"""

    def get_val(key: str, default: str = "") -> str:
        if key not in data or data[key] is None:
            return default
        v = data[key]
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v)

    return [
        content,
        get_val("en"),
        get_val("event_group"),
        get_val("play_type"),
        get_val("sub_type"),
        get_val("hit_location"),
        get_val("fs1"), get_val("fs2"), get_val("fs3"), get_val("fs4"),
        get_val("batter_from"), get_val("batter_to"), get_val("batter_out", "false"),
        get_val("runner_1b_from"), get_val("runner_1b_to"), get_val("runner_1b_out", "false"),
        get_val("runner_2b_from"), get_val("runner_2b_to"), get_val("runner_2b_out", "false"),
        get_val("runner_3b_from"), get_val("runner_3b_to"), get_val("runner_3b_out", "false"),
        get_val("err1_pos"), get_val("err2_pos"), get_val("err3_pos"),
        get_val("is_double_play", "false"), get_val("is_sacrifice", "false"),
        get_val("force_out_hint", "false"), get_val("adv_note"), get_val("runner_notes"),
    ]


def process_batch_worker(
    client: OpenAI,
    model: str,
    batch: List[str],
    batch_idx: int,
) -> Tuple[int, List[str], List[Dict[str, Any]]]:
    """워커: 배치 처리 후 (batch_idx, contents, results) 반환"""
    results = call_model_batch(client, model, batch)
    return (batch_idx, batch, results)


def process_game(
    game_path: str | Path,
    csv_path: str | Path,
    model: str = "gpt-5-nano",
    batch_size: int = 16,
    workers: int = 4,
):
    """게임 파일에서 content 추출 후 LLM 분석하여 CSV에 저장"""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("ERROR: OPENAI_API_KEY not set")
        return

    client = OpenAI(api_key=api_key)

    print(f"Loading: {game_path}")
    all_contents = extract_contents_from_game(game_path)
    existing_contents = load_existing_contents(csv_path)

    to_process = [c for c in all_contents if c not in existing_contents]

    print(f"Total: {len(all_contents)}, Done: {len(existing_contents)}, To do: {len(to_process)}")

    if not to_process:
        print("Nothing to process. Done.")
        return

    # CSV 파일 없으면 헤더 생성
    csv_path = Path(csv_path)
    if not csv_path.exists():
        with open(csv_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(CSV_HEADERS)

    total = len(to_process)
    batches = list(chunked(to_process, batch_size))
    
    print(f"Processing with {workers} workers...")

    write_lock = threading.Lock()
    processed = [0]

    def write_results(batch_contents: List[str], results: List[Dict[str, Any]]):
        with write_lock:
            with open(csv_path, 'a', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                for content, data in zip(batch_contents, results):
                    data.pop("id", None)
                    error_msg = data.get("error")
                    if error_msg:
                        data.setdefault("event_group", "?")
                        print(f"[ERROR] {content[:20]}... -> {error_msg[:100]}")
                    
                    writer.writerow(build_csv_row(content, data))
                    processed[0] += 1
                    eg = data.get("event_group", "?")
                    hl = data.get("hit_location", "-")
                    fs1 = data.get("fs1", "-")
                    print(f"[{processed[0]}/{total}] [{eg}] loc={hl} fs1={fs1}")
                f.flush()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(process_batch_worker, client, model, batch, idx): idx
            for idx, batch in enumerate(batches)
        }
        
        for future in as_completed(futures):
            try:
                batch_idx, batch_contents, results = future.result()
                write_results(batch_contents, results)
            except Exception as e:
                print(f"[ERROR] Batch failed: {e}")

    print(f"\nDone! Processed {processed[0]} contents.")


def main():
    """cpbl-mapping 명령어 진입점"""
    parser = argparse.ArgumentParser(
        description="Generate content_mapping.csv using LLM"
    )
    parser.add_argument("--game", type=str, help="직접 game JSON 경로 지정")
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument("--game-num", type=int, help="data/live_log/{year}/game_XXXX.json 번호")
    parser.add_argument("--csv", default="data/content_mapping.csv")
    parser.add_argument("--model", default="gpt-5-nano", help="OpenAI model name")
    parser.add_argument("--batch-size", type=int, default=16, help="한 번에 보낼 content 개수")
    parser.add_argument("--workers", type=int, default=4, help="병렬 워커 수")
    args = parser.parse_args()

    if args.game:
        game_path = args.game
    elif args.game_num is not None:
        game_path = f"data/live_log/{args.year}/game_{args.game_num:04d}.json"
    else:
        print("ERROR: --game 또는 --game-num 중 하나는 반드시 필요")
        return 1

    if not Path(game_path).exists():
        print(f"ERROR: {game_path} not found")
        return 1

    process_game(
        game_path=game_path,
        csv_path=args.csv,
        model=args.model,
        batch_size=args.batch_size,
        workers=args.workers,
    )
    return 0


if __name__ == "__main__":
    exit(main())
