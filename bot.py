import os
import random
import re
from datetime import datetime, timezone
import requests
from janome.tokenizer import Tokenizer

# ==========================================
# 設定（https://pokeski.fd-sns.com を使用）
# ==========================================
INSTANCE_URL = "https://pokeski.fd-sns.com"
ACCESS_TOKEN = os.environ.get("MISSKEY_TOKEN")
VISIBILITY = "public"  # 必要に応じて "home" に変更可能
POST_INTERVAL_MINUTES = 12  # 15分おき実行に対し、12分以上経過で投稿

# 混乱リアクション候補
CONFUSE_REACTIONS = ["😵‍💫", "❓", "😇", "🥴"]

# 混乱エルフーンの基本語彙（TLの文章が少ない時の補強用）
BASE_CORPUS = [
    "フィラのみ食べたら目がぐるぐるするよぉ〜😵‍💫",
    "わたげがふわふわ飛んでいく〜どこいくの〜？❓",
    "しぶいよぉ〜！なんでこんなにしぶいの〜！🥴",
    "かぜにのってどこまでも〜あれ、ここはどこ？😇",
    "エルフーンは今日も元気……じゃないかも〜ぐるぐる〜😵‍💫",
    "わたげがいっぱい増えちゃった〜！ふわふわ〜🥴",
    "右と左がわからないよぉ〜！どっちが前〜？❓",
]

HEADERS = {
    "Content-Type": "application/json",
}

def call_api(endpoint, payload=None):
    if payload is None:
        payload = {}
    payload["i"] = ACCESS_TOKEN
    url = f"{INSTANCE_URL}/api/{endpoint}"
    res = requests.post(url, json=payload, headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()

def get_all_users(endpoint, my_id):
    """フォロワーまたはフォロー中の全ユーザーIDを取得する"""
    user_ids = set()
    until_id = None
    while True:
        payload = {"userId": my_id, "limit": 100}
        if until_id:
            payload["untilId"] = until_id
        data = call_api(endpoint, payload)
        if not data:
            break
        for item in data:
            target = item.get("follower") or item.get("followee")
            if target and "id" in target:
                user_ids.add(target["id"])
        if len(data) < 100:
            break
        until_id = data[-1]["id"]
    return user_ids

def sync_follows(my_id):
    """自動フォロバ＆リムバ"""
    try:
        followers = get_all_users("users/followers", my_id)
        following = get_all_users("users/following", my_id)

        # リムバ（フォロー解除された相手を解除）
        to_unfollow = following - followers
        for uid in to_unfollow:
            try:
                call_api("following/delete", {"userId": uid})
                print(f"リムバ完了: {uid}")
            except Exception as e:
                print(f"リムバエラー ({uid}): {e}")

        # フォロバ（新しくフォローされた相手をフォロー）
        to_follow = followers - following
        for uid in to_follow:
            try:
                call_api("following/create", {"userId": uid})
                print(f"フォロバ完了: {uid}")
            except Exception as e:
                print(f"フォロバエラー ({uid}): {e}")

        return following | to_follow
    except Exception as e:
        print(f"フォロー同期エラー: {e}")
        return set()

def react_to_following_notes(my_id, following_ids):
    """フォローしてる人の投稿に 😵‍💫 ❓ 😇 🥴 のランダムリアクションをつける"""
    if not following_ids:
        return
    try:
        # ホームTL（フォロー中の人の投稿が流れる）を取得
        notes = call_api("notes/timeline", {"limit": 20})
        for note in notes:
            user = note.get("user", {})
            uid = user.get("id")
            # 自分自身の投稿、またはフォロー外（RN元など）はスキップ
            if uid == my_id or uid not in following_ids:
                continue
            # すでに自分がリアクション済みならスキップ（二重リアクション防止）
            if note.get("myReaction"):
                continue

            reaction = random.choice(CONFUSE_REACTIONS)
            try:
                call_api("notes/reactions/create", {
                    "noteId": note["id"],
                    "reaction": reaction
                })
                print(f"リアクション付与 ({reaction}) -> note:{note['id']}")
            except Exception as e:
                print(f"リアクションエラー ({note['id']}): {e}")
    except Exception as e:
        print(f"タイムラインリアクション処理エラー: {e}")

def check_should_post(my_id):
    """前回投稿からの経過時間をチェック"""
    notes = call_api("users/notes", {"userId": my_id, "limit": 5})
    if not notes:
        return True
    last_created_at = notes[0]["createdAt"]
    last_time = datetime.fromisoformat(last_created_at.replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    diff_minutes = (now - last_time).total_seconds() / 60.0
    print(f"前回投稿からの経過時間: {diff_minutes:.1f}分")
    return diff_minutes >= POST_INTERVAL_MINUTES

def clean_text(text):
    """URL、メンション、カスタム絵文字、改行を整理"""
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'@[a-zA-Z0-9_.-]+(@[a-zA-Z0-9_.-]+)?', '', text)
    text = re.sub(r':[a-zA-Z0-9_]+:', '', text)
    return text.strip()

def generate_markov_text(my_id):
    """ローカルTL＋基本語彙からマルコフ連鎖で混乱文を生成"""
    sentences = list(BASE_CORPUS)

    try:
        notes = call_api("notes/local-timeline", {"limit": 30})
        for note in notes:
            user = note.get("user", {})
            if user.get("id") == my_id or user.get("isBot"):
                continue
            raw_text = note.get("text")
            if not raw_text:
                continue
            cleaned = clean_text(raw_text)
            for line in cleaned.splitlines():
                if len(line) >= 2:
                    sentences.append(line)
    except Exception as e:
        print(f"ローカルTL取得エラー: {e}")

    t = Tokenizer()
    markov_dict = {}
    starts = []

    for sentence in sentences:
        tokens = [token.surface for token in t.tokenize(sentence)]
        if len(tokens) < 2:
            continue
        starts.append((tokens[0], tokens[1]))
        for i in range(len(tokens) - 2):
            key = (tokens[i], tokens[i + 1])
            next_word = tokens[i + 2]
            markov_dict.setdefault(key, []).append(next_word)
        last_key = (tokens[-2], tokens[-1])
        markov_dict.setdefault(last_key, []).append(None)

    if not starts:
        return random.choice(BASE_CORPUS)

    w1, w2 = random.choice(starts)
    result = [w1, w2]

    for _ in range(35):
        next_candidates = markov_dict.get((w1, w2))
        if not next_candidates:
            break
        w3 = random.choice(next_candidates)
        if w3 is None:
            break
        result.append(w3)
        w1, w2 = w2, w3

    generated = "".join(result)
    if random.random() < 0.6:
        generated += random.choice(["😵‍💫", "❓", "😇", "🥴", "〜"])
    return generated

def main():
    if not ACCESS_TOKEN:
        raise ValueError("環境変数 MISSKEY_TOKEN が設定されていません。")

    me = call_api("i")
    my_id = me["id"]

    # 1. 自動フォロバ＆リムバ
    following_ids = sync_follows(my_id)

    # 2. フォロー中の人の投稿に混乱リアクション（毎回実行）
    react_to_following_notes(my_id, following_ids)

    # 3. 投稿間隔チェック＆マルコフ連鎖投稿
    if not check_should_post(my_id):
        print("まだ投稿間隔に達していないため投稿をスキップします。")
        return

    speech = generate_markov_text(my_id)
    call_api("notes/create", {
        "text": speech,
        "visibility": VISIBILITY
    })
    print(f"投稿完了: {speech}")

if __name__ == "__main__":
    main()
