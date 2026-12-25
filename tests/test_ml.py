import pickle
import random

import pytest
import torch

from app.ml.features import NUM_BUCKETS, build_feature_text, token_ids
from app.ml.model import ModelConfig, TriageNet, load_checkpoint, save_checkpoint
from app.ml.trainer import (Example, TrainingError, collate, stratified_split, train_triage)
from app.ml.triage import LocalTriage
from tests.helpers import make_email

SKIP_WORDS = "unsubscribe newsletter weekly digest sale discount offer deals promotion webinar update subscribe".split()
ACTION_WORDS = "please review could you confirm tomorrow proposal meeting deadline contract question reply urgent".split()
FYI_WORDS = "invoice receipt payment shipped confirmed statement balance notification order delivered".split()


def synth(n_per_class: int = 120, seed: int = 3) -> list[Example]:
    rng = random.Random(seed)
    out = []
    for _ in range(n_per_class):
        for label, words, domain, extra in (("skip", SKIP_WORDS, "mail.promo.com", ["unsub:1"]),
                                            ("action", ACTION_WORDS, "corp.com", ["unsub:0"]),
                                            ("fyi", FYI_WORDS, "bank.com", ["unsub:0"])):
            toks = [f"sd:{domain}", "role:direct"] + extra + [f"s:{rng.choice(words)}" for _ in range(2)]
            toks += [rng.choice(words) for _ in range(12)] + [rng.choice("the a and of to in".split()) for _ in range(6)]
            out.append(Example(" ".join(toks), label))
    return out


def test_features_are_deterministic_and_bounded():
    e = make_email(subject="Weekly Digest!", body="Click to unsubscribe from our newsletter", unsub=True,
                   sender_email="news@letters.io")
    text = build_feature_text(e)
    assert text.startswith("sd:letters.io se:news@letters.io role:direct unsub:1 thread:0 s:weekly s:digest")
    ids = token_ids(text)
    assert ids == token_ids(text) and all(0 <= i < NUM_BUCKETS for i in ids)
    import zlib
    assert token_ids("hello")[0] == zlib.crc32(b"hello") % NUM_BUCKETS  # stable across processes
    assert len(token_ids("w " * 1000)) == 256


def test_collate_builds_flat_ids_and_offsets():
    ids, offsets, labels = collate([([1, 2, 3], 0), ([4], 2), ([], 1)])
    assert ids.tolist() == [1, 2, 3, 4] and offsets.tolist() == [0, 3, 4] and labels.tolist() == [0, 2, 1]


def test_model_forward_shape_and_empty_bag():
    net = TriageNet()
    out = net(torch.tensor([1, 2, 3, 4]), torch.tensor([0, 3, 4]))  # last bag is empty
    assert out.shape == (3, 3) and torch.isfinite(out).all()


def test_stratified_split_keeps_every_class_in_both_sets():
    train, val = stratified_split(synth(20), 0.2, 1)
    assert len(train) + len(val) == 60
    for part in (train, val):
        assert {e.label for e in part} == {"skip", "action", "fyi"}


def test_training_learns_and_marks_model_safe():
    result = train_triage(synth(), epochs=30)
    assert result.metrics["accuracy"] >= 0.95
    assert result.history[-1]["train_loss"] < result.history[0]["train_loss"]  # loss decreased via backprop
    assert result.metrics["per_class"]["skip"]["precision"] >= 0.95
    assert result.auto_skip_safe and 0.8 <= result.skip_threshold <= 0.99
    assert result.n_train + result.n_val == 360


def test_training_is_reproducible():
    a = train_triage(synth(60), epochs=5, seed=11)
    b = train_triage(synth(60), epochs=5, seed=11)
    assert a.metrics == b.metrics and a.history == b.history


def test_training_rejects_insufficient_or_unusable_data():
    with pytest.raises(TrainingError, match="at least"):
        train_triage(synth(10))
    with pytest.raises(TrainingError, match="skip"):
        train_triage([e for e in synth(100) if e.label != "skip"])


def test_noisy_labels_are_not_marked_safe():
    rng = random.Random(0)
    noisy = [Example(e.feature_text, rng.choice(["skip", "action", "fyi"])) for e in synth(100)]
    result = train_triage(noisy, epochs=15)
    assert not result.auto_skip_safe and result.skip_threshold == 1.0


def test_checkpoint_roundtrip_gives_identical_predictions():
    net = TriageNet(ModelConfig(embed_dim=8, hidden=8))
    net.eval()
    blob = save_checkpoint(net, {"skip_threshold": 0.9})
    loaded, extra = load_checkpoint(blob)
    ids, offs = torch.tensor([5, 6, 7, 8]), torch.tensor([0, 2])
    assert torch.allclose(net(ids, offs), loaded(ids, offs)) and extra == {"skip_threshold": 0.9}


def test_loading_refuses_malicious_pickles():
    class Evil:
        def __reduce__(self):
            return (eval, ("__import__('os').system('echo pwned')",))

    import io
    buf = io.BytesIO()
    torch.save({"state_dict": Evil(), "config": {}}, buf)
    with pytest.raises(pickle.UnpicklingError):
        load_checkpoint(buf.getvalue())
    with pytest.raises(pickle.UnpicklingError):
        load_checkpoint(pickle.dumps({"x": 1}))


@pytest.fixture(scope="module")
def trained():
    return train_triage(synth(), epochs=30)


def spam_email(**kw):
    base = dict(subject="Weekly newsletter: big sale", body=" ".join(SKIP_WORDS * 2), unsub=True,
                sender_email="deals@mail.promo.com")
    base.update(kw)
    return make_email(1, **base)


def test_local_triage_skips_confident_newsletters_only(trained):
    lt = LocalTriage.from_blob(trained.checkpoint, 0.9, [])
    assert lt.decide(spam_email())[0] == "skip"
    personal = make_email(2, subject="Please review the proposal", body=" ".join(ACTION_WORDS * 2),
                          sender_email="boss@corp.com")
    assert lt.decide(personal) is None


def test_local_triage_hard_guards(trained):
    lt = LocalTriage.from_blob(trained.checkpoint, 0.9, ["deals@mail.promo.com"])
    assert lt.decide(spam_email()) is None  # priority sender is never auto-skipped
    lt2 = LocalTriage.from_blob(trained.checkpoint, 0.9, ["@mail.promo.com"])
    assert lt2.decide(spam_email()) is None  # domain priority
    lt3 = LocalTriage.from_blob(trained.checkpoint, 0.9, [])
    assert lt3.decide(spam_email(role="sent")) is None and lt3.decide(spam_email(role="self")) is None


def test_local_triage_respects_unsafe_model_and_user_threshold(trained):
    model, _ = load_checkpoint(trained.checkpoint)
    assert LocalTriage(model, 0.9, False, 0.5, []).decide(spam_email()) is None
    assert LocalTriage(model, 0.9, True, 1.0, []).decide(spam_email()) is None  # threshold above any confidence
    assert LocalTriage(model, 0.9, True, 0.5, []).decide(spam_email()) is not None
