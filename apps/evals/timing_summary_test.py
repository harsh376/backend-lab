import json

from apps.evals.timing_summary import main, summarize_run


def case(*timings):
    turns = [{"number": n, "timing": t} for n, t in enumerate(timings, start=1)]
    return {"output": {"status": "COMPLETED", "result": {"loop_turns": turns}}}


FIRST = {
    "wall_ms": 9000,
    "load_ms": 0,
    "prefill_ms": 2000,
    "decode_ms": 6800,
    "prefill_tokens": 2000,
    "decode_tokens": 340,
    "prompt_tokens_estimate": 2000,
}
# Most of the second turn's prompt was a cached prefix.
SECOND = {
    **FIRST,
    "prefill_ms": 500,
    "prefill_tokens": 500,
    "prompt_tokens_estimate": 3000,
}


def test_summarizes_all_turns_and_each_turn_number():
    summary = summarize_run(
        [case(FIRST, SECOND), case(FIRST), {"output": {"status": "FAILED"}}]
    )
    overall = summary["all_turns"]
    assert overall["turns"] == 3
    assert overall["prefill_ms"]["median"] == 2000
    assert overall["prefill_ms"]["total"] == 4500
    assert overall["decode_tokens_per_s"] == 50.0
    assert overall["prefill_tokens_per_s"] == 1000.0
    assert overall["prompt_cached_share"] == round(1 - 4500 / 7000, 3)
    assert summary["by_turn"][1]["turns"] == 2
    assert summary["by_turn"][2]["prompt_cached_share"] == round(1 - 500 / 3000, 3)


def test_turns_without_timing_are_skipped():
    assert summarize_run([case({})]) == {"all_turns": {"turns": 0}, "by_turn": {}}


def test_main_reads_a_results_file(tmp_path, capsys):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"results": [case(FIRST)]}))
    assert main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["all_turns"]["turns"] == 1
