"""Independent synthetic named self-report binding, no quality or naturalness claim."""

from copy import deepcopy

import pytest
from test_long_term_continuity import chat

from agh_cgk.user_relation import bound_named
from agh_cgk.user_relation.notebook import LocalNotebook
from agh_cgk.user_relation.open_memory import DAY, key
from agh_cgk.user_relation.privacy import AuditMode, PrivacyPolicy

SAVE = "请记住，调配矿物颜料又叫青蓝试色，让我很自豪。"
ASK = "关于青蓝试色，我当时说过自己是什么感受？"
CORRECT = "更正关于青蓝试色的感受记录：我当时是紧张，不是自豪。"


def make(path, **kw):
    return chat(
        open_memory=True, bound_named_memory=True, notebook=LocalNotebook(path / "notes.db", automatic=True), **kw
    )


def test_explicit_alias_read_and_correction_roundtrip(tmp_path):
    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    r.converse(user_message="记住：颜料盒留在工作台")
    assert r.converse(user_message=ASK)["named_memory_status"] == "recalled"
    out = r.converse(user_message=CORRECT)
    assert out["named_memory_status"] == "corrected" and out["llm_calls"] == 0
    remembered = r.converse(user_message=ASK)
    assert remembered["emotional_memory_recall"]["prior_scene"] == "紧张"
    assert remembered["emotional_memory_recall"]["prior_transition"] is None
    assert "自豪" not in remembered["text"] and remembered["llm_calls"] == 0
    assert "紧张" in remembered["text"]
    assert "工作台" in r.converse(user_message="回忆：颜料盒")["text"]
    assert not r.ctx.llm.calls and r.ctx.store.verify()
    profile = tmp_path / "profile.json"
    r.persist_state(profile)
    original = profile.read_bytes()
    assert "青蓝试色".encode() not in original
    s = make(tmp_path)
    s.load_state(profile)
    s.ctx.llm = None
    assert "紧张" in s.converse(user_message="我那天做调配矿物颜料那会儿是什么心情？")["text"]
    while s.rollback_learning():
        for row in s.dialogue.prefs.named_events.values():
            assert "自豪" not in (row["mood"], row["prior"])
    assert profile.read_bytes() == original


def test_compare_and_set_denies_wrong_old(tmp_path):
    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    before = deepcopy(r.dialogue.prefs.named_events)
    out = r.converse(user_message=CORRECT.replace("自豪", "失落"))
    assert out["named_memory_status"] == "conflict"
    assert r.dialogue.prefs.named_events == before
    assert out["llm_calls"] == 0


def test_finite_exact_label_ambiguous_and_unknown(tmp_path):
    r = make(tmp_path)
    for s in ("请记住，整理标本，让我很自豪。", "请记住，做整理标本，让我很失落。"):
        r.converse(user_message=s, reply_text="好。")
    out = r.converse(user_message="我那天做整理标本时是什么心情？")
    assert out["named_memory_status"] == "ambiguous" and out["emotional_memory_recall"] is None
    out = r.converse(user_message="关于珊瑚图册，我当时说过自己是什么心情？")
    assert out["named_memory_status"] == "missing"
    assert out["llm_calls"] == 0 and not r.ctx.llm.calls
    # Mutation is exact, not prefix inference.
    r.converse(user_message="更正关于整理标本的感受记录：我当时是紧张，不是自豪。")
    rows = r.dialogue.prefs.named_events
    assert rows[key("整理标本")]["mood"] == "紧张"
    assert rows[key("做整理标本")]["mood"] == "失落"


def test_private_and_sensitive_refuse_without_read_or_write(tmp_path):
    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    before = deepcopy(r.dialogue.prefs.named_events)
    out = r.converse(user_message="关于身份密码，我当时说过自己是什么心情？")
    assert out["named_memory_status"] == "blocked"
    r.ctx.privacy = PrivacyPolicy(AuditMode.PRIVACY_ONLY)
    for msg in (ASK, CORRECT, "忘掉关于青蓝试色的感受记录。"):
        out = r.converse(user_message=msg)
        assert out["named_memory_status"] == "private" and out["emotional_memory_recall"] is None
        assert out["llm_calls"] == 0
    assert before == r.dialogue.prefs.named_events and not r.ctx.llm.calls


def test_expired_or_checkpoint_only_forget(tmp_path):
    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    # Simulate the active-only deletion after a later admitted change/expiry,
    # with one checkpoint still retaining a historical record.
    r.converse(user_message="请记住，校对图册，让我很平静。", reply_text="好。")
    k = key("调配矿物颜料")
    assert any(k in c["prefs"]["named_events"] for c in r.dialogue.checkpoints)
    r.dialogue.prefs.named_events.pop(k)
    out = r.converse(user_message="忘掉关于青蓝试色的感受记录。")
    assert out["named_memory_status"] == "deleted"
    for c in r.dialogue.checkpoints:
        assert k not in c["prefs"]["named_events"]
    while r.rollback_learning():
        assert k not in r.dialogue.prefs.named_events
    assert r.converse(user_message=ASK)["named_memory_status"] == "missing"


@pytest.mark.parametrize(
    "text",
    [
        "朋友说：" + ASK,
        "如果" + ASK,
        "“" + ASK + "”",
        ASK + "再帮我写邮件",
        "我不是那天做青蓝试色时是什么心情",
        "更正关于青蓝试色的感受记录：我当时是紧张，不是自豪。再帮我保存密码",
        "假设" + CORRECT,
        "忘掉关于青蓝试色的感受记录。顺便删全部",
    ],
)
def test_out_of_scope_parser_does_not_claim_binding(text):
    assert bound_named.parse(text) is None


def test_default_no_route_and_verbatim_unaffected(tmp_path):
    r = chat("这是普通模型回复。", open_memory=True)
    r.converse(user_message=SAVE, reply_text="好。")
    out = r.converse(user_message=ASK, learn_unknown=False, retry_repetition=False)
    assert "named_memory_status" not in out and len(r.ctx.llm.calls) == 1
    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    out = r.converse(user_message=ASK, reply_text="原样答复。", style="verbatim")
    assert "named_memory_status" not in out
    with pytest.raises(ValueError):
        chat(bound_named_memory=True)


def test_expired_recall_does_not_bind():
    from agh_cgk.user_relation.open_memory import observe

    data = observe({}, SAVE, 0)
    assert bound_named.bind(data, bound_named.parse(ASK), 91 * DAY) == ("missing", None)
    assert bound_named.bind(data, bound_named.parse("忘掉关于青蓝试色的感受记录。"), 91 * DAY)[0] == "bound"


def test_denied_update_keeps_active_and_checkpoint_bytes(tmp_path, monkeypatch):
    import agh_cgk.relation as relation

    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    before = deepcopy(r.dialogue.export())
    monkeypatch.setattr(relation, "authorize_change", lambda *args, **kwargs: False)
    out = r.converse(user_message=CORRECT)
    assert out["named_memory_status"] == "denied" and out["llm_calls"] == 0
    assert r.dialogue.export() == before


def test_forget_alias_reuse_ambiguity_refuses(tmp_path):
    from agh_cgk.user_relation.open_memory import DAY, observe

    r = make(tmp_path)
    r.converse(user_message=SAVE, reply_text="好。")
    # Model two distinct records that shared an alias in separate expired
    # epochs. An erase by that alias alone cannot just pick one.
    historical = deepcopy(r.dialogue.prefs.named_events)
    current = observe({}, "请记住，织补图腾又叫青蓝试色，让我很开心。", 91 * DAY)
    r.dialogue.prefs.named_events = current
    r.dialogue.checkpoints[-1]["prefs"]["named_events"] = historical
    before = deepcopy(r.dialogue.export())
    o = r.converse(user_message="忘掉关于青蓝试色的感受记录。")
    assert o["named_memory_status"] == "ambiguous" and o["llm_calls"] == 0
    assert r.dialogue.export() == before
