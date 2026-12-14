"""What gets saved: the framework's one written rubric for memory.

Every prompt in which the framework asks a model to decide what to
store, to judge what was stored, or to sum up a generation for the next
one takes its rules from here, so the rules are written once:

- the review gate's brief (review_gate.REVIEW_BRIEF, review_prompt);
- dreaming's doctrine (dream_memory._DOCTRINE, prompt);
- the memory proposal (runner/extract.proposal_text), the one place
  the transcript miner's sentences reach a model (the miner itself is
  mechanical: a keyword test, no model call);
- the handoff request at a rollover (runner/rollover.handoff_request_text),
  which every runner kind sends.

The texts are STATIC: no turn, cousin, time or store goes into them. None
of them is in a cached prefix today: each rides in a message of its own
(a review call, a dreaming session's prompt, an inbox row, the handoff
request). The handoff tool's description is left as it was on purpose:
it is rendered into every session's system prompt (runner/contract.py)
and its tool definitions, so a rule there would move every cousin's
cached prefix. Should a rule ever go there, it MUST stay static, and the
move is a release change (tests/runner/test_contract_lanes.py pins the
bytes).

Each rule is (key, text). The key is for code and tests; the text is
what a model reads. The store enforces what it can by itself (an
operator-level write without a cite is refused, framework and tool level
without one is written as conclusion); the rubric is the rest, the
judgement no code can make."""

# The rules for every memory write: what a claim may say and at what level.
RULES = (
    ("shown",
     "Save only what the conversation or a tool result actually shows. Your own"
     " reading of it is at most a conclusion."),
    ("stated",
     "Never infer a person's traits, feelings or preferences. Save one only when"
     " that person stated it."),
    ("dead-ends",
     "A setup failure, a dead end or \"tool X is broken\" is not a lesson until it"
     " was tried again and failed again. Even then it holds for that setup at that"
     " time: never save it as a general fact."),
    ("one-claim",
     "One claim per topic. Two independent facts get two topics; a correction"
     " retires the claim it corrects."),
    ("operator-cite",
     "An operator-level entry carries the cite of the message where the operator"
     " said it (a chat message id, or a quote and its date). Without that cite it"
     " is not operator-level."),
    ("uncertain",
     "A claim that is not certain is stored as a hypothesis, not as a conclusion."),
)

# The rules a handoff adds: the next generation cannot ask what you meant.
HANDOFF_RULES = (
    ("unverified",
     "Mark every claim you have not verified as unverified, in position,"
     " next_action and status alike. In learned, give such a claim level"
     " hypothesis."),
    ("verbatim",
     "Keep the operator's own recent words verbatim: quote what they asked for"
     " and decided, in quotation marks, instead of retelling it."),
)

HEADING = "What gets saved (the framework's memory rubric):"
HANDOFF_HEADING = "How to hand off (the framework's memory rubric):"


def render(rules, heading=HEADING):
    """The heading, then the rules numbered from 1, one per line."""
    return "\n".join([heading] + ["%d. %s" % (n, text)
                                  for n, (_key, text) in enumerate(rules, 1)])


def numbers(*keys):
    """The numbers STORE gives these rules, as words: "1, 2 or 3". For a
    prompt that names rules by number (static: the order is fixed here)."""
    order = [k for k, _text in RULES]
    nums = [str(order.index(k) + 1) for k in keys]
    return nums[0] if len(nums) == 1 else "%s or %s" % (", ".join(nums[:-1]), nums[-1])


def rule(key):
    """One rule's text by its key (KeyError for an unknown key)."""
    return dict(RULES + HANDOFF_RULES)[key]


# What a model reads before it writes or judges a memory.
STORE = render(RULES)
# What a model reads when it hands off: the store rules (learned becomes
# memory) and the handoff's own two.
HANDOFF = render(RULES + HANDOFF_RULES, HANDOFF_HEADING)
