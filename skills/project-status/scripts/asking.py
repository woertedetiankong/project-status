"""Does an agent's last message leave something for the person to decide? Used for tools that do not record it.

`question(text)` returns (the sentence that asks, or '', whether it asks). An agent that needs an answer mostly says so in
its last paragraph. A little higher up only a line that ends with a question to the person counts, because its options or what
happens next may follow it; other questions there are mostly headings. No model is used, so it can be wrong: the page says "maybe" for these.
"""

from __future__ import annotations

import re

STRONG = re.compile(
    r'(等你|由你|告诉我|说一声|要.{0,6}的话|你(挑|选定|定一下|来定|决定|选哪)|你(同意|点头|确认|批准)(的话|后|了)|如果你(同意|想|准备|希望)|需要你(定|选|决定|确认|批准)|你说[“"「]|let me know|tell me|your (call|ok|okay|approval|decision|'
    r'verdict|go-ahead|pick|choice)|waiting (for|on) you|say the word|needs? your|once you (approve|confirm|ok|pick|choose))',
    re.I,
)
# What sounds the same but needs no answer: something already decided, and an offer to stop what still runs.
SETTLED = re.compile(
    r'((noted|recorded|saved|logged|documented|followed|applied|per|based on) your (call|ok|okay|approval|decision|verdict|pick|choice)|'
    r'your (call|ok|okay|approval|decision|verdict|pick|choice) (is|was|has been) (noted|recorded|saved|applied)|'
    r'tell me when you want (it|them|the \w+) (stopped|closed|shut down)|until you tell me to stop|'
    r'停的?(时候|话)[，,]?(告诉我|说一声)|(告诉我|说一声)[，,]?我(来|就|再|会)?(关|停))',
    re.I,
)
SENTENCE = re.compile(r'[^。！？!?\n]*[。！？!?]+[”"」』）)]*|[^。！？!?\n]+')


def plain(text: str) -> str:
    """Text without code blocks, tables, link targets and Markdown marks."""
    text = re.sub(r'```.*?(```|\Z)', '\n', text, flags=re.S)
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'^\s*\|.*$', '', text, flags=re.M)
    text = re.sub(r'^\s*(#{1,6}|[-*+]|\d+[.)、]|>)\s+', '', text, flags=re.M)
    return re.sub(r'[*`_]{1,3}', '', text)


ABOVE = 6  # lines before the last one in which a question still counts
HEADING = re.compile(r'\s*(#{1,6}\s|\*\*[^*]+\*\*\s*$)')
TO_PERSON = re.compile(
    r'(你|要不要|是不是|能不能|可不可以|行不行|好不好|还是|哪(个|一|种|张|边)|吗[？?]|\bwhich\b|\byour?\b|, or\b|'
    r'(^|[:：,.]\s+)(and |or |so )?(do|does|did|is|are|should|shall|would|could|can|may|will|want)\b)', re.I)
ANSWER = re.compile(r'(不会|不用|不需要|不能|不是|没有|是的|(会|可以|能|有|对)[，。,.]|(yes|no)\b)', re.I)

POLITE = re.compile(r'(还有什么|有什么)(我)?(可以|能)帮|(anything|something) else', re.I)


def question(text: str) -> tuple[str, bool]:
    text = re.split(r'\n\W*(?:Sources|来源|参考)\W*\n', text)[0]
    paragraphs = [one.strip() for one in plain(text).split('\n') if re.search(r'\w', one)]
    if not paragraphs:
        return '', False
    said = [one.strip() for one in SENTENCE.findall(paragraphs[-1]) if one.strip()]
    for one in reversed(said):
        if re.search(r'[?？][）)]*$', one) and not POLITE.search(one):
            return one, True
    for one in reversed(said):
        if STRONG.search(SETTLED.sub('', one)):
            return one, True
    asks = higher(text)
    return asks, bool(asks)


def higher(text: str) -> str:
    """The question just above the end that its options, or a few closing words, follow."""
    text = re.sub(r'```.*?(```|\Z)', '\n', text, flags=re.S)
    lines = [(line, plain(line).strip()) for line in text.split('\n')]
    lines = [(line, said) for line, said in lines if re.search(r'\w', said)][-ABOVE - 1:]
    for (line, said), (_, after) in reversed(list(zip(lines, lines[1:]))):
        if HEADING.match(line) or ANSWER.match(after) or not re.search(r'[?？][）)]*$', said):
            continue
        for one in reversed(SENTENCE.findall(said)):
            if re.search(r'[?？][）)]*$', one) and TO_PERSON.search(one.strip()) and not POLITE.search(one):
                return one.strip()
    return ''
