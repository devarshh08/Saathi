"""Evaluation tools: play test scenarios through the app, grade them with a local model,
write reports and compare runs.

    python -m saathi.evaluation.run --label "after X"        play every scenario (needs Ollama)
    python -m saathi.evaluation.judge eval/results/<run>     grade a run with the local grader model
    python -m saathi.evaluation.compare <before> <after>     compare two runs
    python -m saathi.evaluation.report eval/results/<run>    rebuild a run's report.md
    python -m saathi.evaluation.reddit_collect               make anonymised scenarios from Reddit

Results go to eval/results/<stamp>_<label>/ (results.json and report.md), in the same
format the earlier JavaScript tools wrote, so old and new runs stay comparable.
"""
