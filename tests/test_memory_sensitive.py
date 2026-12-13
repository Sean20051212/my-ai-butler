import pytest

from backend.memory import sensitive
from backend.memory.sensitive import level_of, mask, scan

FAKE_KEY = "sk-" + "a1" * 12                      # not a real key
TEST_CARD = "4111 1111 1111 1111"                 # standard Visa test number
VALID_ID = "A123456789"                           # passes the checksum, not a real person


def kinds(text):
    return [f.kind for f in scan(text)]


@pytest.mark.parametrize("text, kind", [
    ("我的密碼是 hunter2!", "password"),
    ("password: Tr0ub4dor", "password"),
    (f"幫我記一下 {FAKE_KEY}", "api_key"),
    ("api_key = abcdefgh12345678", "api_key"),
    ("驗證碼 482913", "otp"),
    (f"卡號 {TEST_CARD}", "card"),
])
def test_secrets(text, kind):
    assert kind in kinds(text)
    assert level_of(text) == "secret"


def test_password_mask_keeps_the_lead_in():
    assert mask("我的密碼是 hunter2!") == "我的密碼是 〔密碼〕"


def test_card_needs_valid_checksum():
    assert sensitive._luhn_ok("4111111111111111")
    assert not sensitive._luhn_ok("4111111111111112")
    assert kinds("訂單編號 4111 1111 1111 1112") == []


def test_taiwan_id_checksum():
    assert kinds(f"身分證 {VALID_ID}") == ["tw_id"]
    assert level_of(VALID_ID) == "high"
    assert kinds("A123456788") == []          # bad check digit
    assert kinds("A323456789") == []          # second digit must be 1/2/8/9


@pytest.mark.parametrize("text, kind", [
    ("護照號碼 312345678", "passport"),
    ("郵局帳號：0001234 5678901", "bank_account"),
    ("健保卡號 000012345678", "nhi_card"),
])
def test_high(text, kind):
    assert kind in kinds(text)
    assert level_of(text) == "high"


@pytest.mark.parametrize("text, kind", [
    ("手機 0912-345-678", "phone"),
    ("打 +886 912 345 678 給我", "phone"),
    ("家裡電話 02-2345-6789", "phone"),
    ("寄到 someone@example.com", "email"),
    ("生日是 2003/5/17", "birthday"),
    ("我生日 5月17日", "birthday"),
    ("住在台北市大安區復興南路一段100號", "address"),
])
def test_personal(text, kind):
    assert kind in kinds(text)
    assert level_of(text) == "personal"


@pytest.mark.parametrize("text", [
    "資料結構作業三：實作 AVL tree，12/19 週五截止。",
    "演算法期末考在 12/24，考動態規劃",
    "2026 年要考 N3",
    "顯示卡有 16GB",
    "token 數量太多了",          # the word alone is not a secret
    "上次的密碼學作業",
])
def test_ordinary_text_is_clean(text):
    assert scan(text) == []
    assert level_of(text) == "none"


def test_overlap_keeps_most_serious():
    found = scan(f"密碼是 {VALID_ID}")
    assert [f.level for f in found] == ["secret"]


def test_mask_and_labels():
    text = f"身分證 {VALID_ID}，手機 0912345678"
    found = scan(text)
    assert mask(text, found) == "身分證 〔身分證字號〕，手機 〔電話〕"
    assert sensitive.labels(found) == ["身分證字號", "電話"]


def test_max_level():
    assert sensitive.max_level(None, "personal", "high") == "high"
    assert sensitive.max_level() == "none"
