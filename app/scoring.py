"""GATE marking scheme and spaced-revision schedule."""

REVISION_DAYS = (1, 3, 7, 14)


def grade(qtype: str, marks: int, answer, response) -> tuple[bool, float]:
    """Return (is_correct, score).

    MCQ: a wrong answer loses one third of the marks.
    MSQ: all correct options and no others; no negative or partial marks.
    NAT: numeric answer inside [low, high]; no negative marks.
    An unanswered question scores zero.
    """
    if response is None or response == [] or response == "":
        return False, 0.0
    if qtype == "MCQ":
        correct = response == answer
        return correct, float(marks) if correct else -marks / 3
    if qtype == "MSQ":
        correct = isinstance(response, list) and sorted(response) == sorted(answer)
    elif qtype == "NAT":
        try:
            correct = answer[0] <= float(response) <= answer[1]
        except (TypeError, ValueError):
            correct = False
    else:
        raise ValueError(f"unknown question type: {qtype}")
    return correct, float(marks) if correct else 0.0


def next_stage(stage: int | None, correct: bool) -> int | None:
    """Next revision stage, or None if the question needs no revision."""
    if not correct:
        return 0
    if stage is None or stage + 1 >= len(REVISION_DAYS):
        return None
    return stage + 1
