"""Resolve conversational turns without granting a new project or action scope."""

import re

from .knowledge import retrieve

_THANKS = re.compile(r"(?:thank(?:s| you)(?: so much| very much| a lot)?|cheers|much appreciated)")
_ACK = re.compile(r"(?:ok(?:ay)?|got it|understood|noted|makes sense|all right|alright|cool)")
_YES = re.compile(r"(?:y|yes|yeah|yep|yup|sure|please do|yes please|yes,? please do)")
_NO = re.compile(r"(?:no|nope|nah|no thanks|no,? thank you|not now|no,? not now)")
# A short language/framework declaration is a clarification, not a new
# task. The newest declared runtime wins for example selection.
_RUNTIME = re.compile(
    r"(?:i (?:use|am using)|i'm using|we (?:use|are using)|we're using)"
    r"\s+(express(?:\.js)?|node(?:\.js|js)?|javascript|typescript|"
    r"nestjs|next\.js|python|php|django|laravel|fastapi|flask|go|golang|"
    r"java|spring boot|ruby(?: on rails)?|rails|rust|c#|\.net|asp\.net)"
    r"(?:\s+(?:as|for|on) (?:my|our|the) (?:backend|server))?"
)
_DEPENDENT = re.compile(
    r"(?:it|that|this) (?:still )?(?:doesn\x27t|does not|didn\x27t|did not|won\x27t) work"
    r"|(?:same|still the same)(?: error| issue| problem)?"
    r"|still (?:failing|not working)"
    r"|(?:ok(?:ay)?[, ]+)?(?:but )?i (?:don\x27t understand|am not getting you|am confused)"
    r"|(?:can you )?(?:simplify it|show me|show me the complete example|explain again)"
    r"|(?:how do i (?:start|test it)|where do i put (?:that|the) code|"
    r"what if my server goes offline)"
    r"|(?:what|and what) (?:next|now)"
    r"|(?:why|how) (?:is|was|did|does) (?:that|this|it)"
    r"|(?:and |but )?(?:why|how|then what|go on|tell me more)"
)


def followup_kind(question):
    """Match whole, short conversational signals, not compound requests."""
    text = " ".join(question.casefold().replace("’", "'").split()).rstrip(".!?")
    if len(text) > 80:
        return None
    if _RUNTIME.fullmatch(text):
        return "dependent"
    for pattern, kind in (
        (_THANKS, "thanks"), (_ACK, "ack"), (_YES, "yes"), (_NO, "no"),
        (_DEPENDENT, "dependent"),
    ):
        if pattern.fullmatch(text):
            return kind
    return None


def contextual_answer(kind, previous, question=""):
    """Return a brief reply or reviewed references for the existing answer engine."""
    if kind == "thanks":
        return "You're welcome. Let me know if anything else comes up.", []
    if kind == "no":
        return "No problem. We can leave that for now.", []
    if kind == "ack":
        return "Got it. Let me know if you'd like to keep going.", []

    # Only an immediately preceding assistant question can give an affirmative
    # reply meaning. A plain “yes” never approves a ticket or other action.
    if kind == "yes" and not (
        previous
        and previous[-1]["role"] == "assistant"
        and previous[-1]["content"].rstrip().endswith("?")
    ):
        return "Got it. What would you like help with next?", []

    # Use the most recent substantive customer message from this authorized
    # transcript. Never use an assistant-generated topic or stale unrelated turn
    # as an authority for retrieval, and don't reauthorize diagnostics here.
    topic = ""
    clarifications = []
    for message in reversed(previous):
        if message["role"] != "user":
            continue
        prior = message["content"]
        prior_kind = followup_kind(prior)
        if not prior_kind:
            topic = prior
            break
        if prior_kind == "dependent":
            clarifications.append(prior)
    if not topic and question.casefold().startswith("how do i start"):
        topic = "integrate my application"
    if topic and "offline" in question.casefold():
        topic = "Delivery attempts failures and retries"
    elif topic and "start" in question.casefold() and re.search(
        r"\b(?:integrations?|providers?)\b", topic, re.I
    ):
        topic = "integrate my application"
    elif topic and kind == "dependent":
        # Retrieval must see the current clarification as well as the latest
        # substantive user topic. Retain intervening dependent turns (e.g. a
        # newly stated runtime or request for code), but never older topics or
        # model-generated claims. This context is used only for public retrieval.
        topic = " ".join([topic, *reversed(clarifications), question])
    runtime = None
    for clarification in [question, *clarifications]:
        normalized = " ".join(clarification.casefold().replace("’", "'").split()).rstrip(".!?")
        match = _RUNTIME.fullmatch(normalized)
        if match:
            runtime = match.group(1)
            break
    references = retrieve(topic, runtime=runtime) if topic else []
    if references:
        return None, references
    if kind == "dependent":
        return (
            "What are you trying to fix, and what happens now? If there’s an error, "
            "share the status code or a short description without credentials.",
            [],
        )
    return "Which part should we pick up from?", []
