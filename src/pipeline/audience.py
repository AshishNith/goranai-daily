"""Audience fit: GoRan AI Daily is for a general audience, not for ML engineers.

`fit(item)` returns a multiplier for the heuristic score. Everyday, usable topics are lifted; jargon-heavy or
research-only topics are pushed down (never to zero, so a slow news day still has something to post).
The Haiku ranker applies the same rule with more judgement; this just makes sure its shortlist is sane.
"""
from __future__ import annotations

import re

from .models import Item

# Words that mean "this is for specialists".
JARGON = re.compile(
    r"\b(benchmarks?|inference|quantiz\w*|transformers?|moe|mixture[- ]of[- ]experts|lora|qlora|cuda|kernels?|"
    r"tokeni[sz]\w*|rlhf|dpo|grpo|fine-?tun\w*|embeddings?|vector (?:db|database|store)|gguf|safetensors|"
    r"weights|parameters?|\d+(?:\.\d+)?[bm]\b|\d+b-a\d+b|attention|latent|diffusion|compiler|runtime|sdk|"
    r"framework|orchestrat\w*|pipelines?|schema|protocol|ablation|theorem|proof|mathematic\w*|reinforcement|"
    r"architecture|throughput|latency|gpu|tpu|llama\.cpp|vllm|rag|mcp|agentic)\b", re.I)

# Words that mean "a normal person can use or care about this".
EVERYDAY = re.compile(
    r"\b(free|app|apps|chatgpt|claude|gemini|copilot|siri|alexa|photo|photos|video|image|images|voice|music|"
    r"study|students?|teachers?|learn\w*|resume|job|jobs|career|money|save|saves|productivity|email|writing|"
    r"write|notes?|meeting|search|browser|phone|iphone|android|windows|mac|kids|health|doctor|shopping|travel|"
    r"school|work|tool|tools|assistant|chatbot|prompt|prompts|how to|beginners?|easy|tips?|guide|course|"
    r"google|microsoft|apple|meta|openai|anthropic|amazon|samsung|tesla|nvidia)\b", re.I)

PAPER_PENALTY = 0.35        # research papers are rarely a good first post for beginners


# Never post these, whatever the format.
UNSAFE = re.compile(r"\b(porn\w*|nsfw|nudif\w*|undress\w*|casino|gambling|nude|naked|lingerie|bikini|underwear|"
                    r"briefs|strip(?:s|ped|ping)? (?:my|her|his|their)|sex|sexual\w*|explicit|erotic\w*|onlyfans|"
                    r"child abuse|self[- ]harm|suicide)\b", re.I)
# Never recommend a repo or tool that advertises these.
UNSAFE_PRODUCT = re.compile(
    r"\b(uncensored|abliterat\w*|jailbr\w*|crack(?:ed|er)?|keygen|aimbot|cheats?|stealer|deepfakes?|face[- ]?swap\w*|"
    r"free (?:api )?(?:keys?|tokens?|credits)|\d+ (?:billion|million) tokens|unlimited tokens)\b", re.I)


def safe(it: Item) -> bool:
    text = f"{it.title.replace('-', ' ').replace('_', ' ')} {it.title} {it.text[:600]}"
    if UNSAFE.search(text):
        return False
    return not (it.kind in ("repo", "tool") and UNSAFE_PRODUCT.search(text))


def fit(it: Item) -> float:
    text = f"{it.title} {it.text[:400]}"
    jargon = len(JARGON.findall(it.title)) * 2 + len(JARGON.findall(it.text[:400]))
    everyday = len(EVERYDAY.findall(it.title)) * 2 + len(EVERYDAY.findall(it.text[:400]))
    m = 1.0 + 0.18 * min(everyday, 5) - 0.22 * min(jargon, 5)
    if it.kind == "paper":
        m *= PAPER_PENALTY
    if re.search(r"\d+(?:\.\d+)?[bm]\b|\bv?\d+\.\d+(?:\.\d+)?\b", it.title, re.I):   # model sizes / version numbers
        m *= 0.8
    if len(text.strip()) < 20:
        m *= 0.5
    return max(0.15, m)


def is_real_repo(it: Item) -> bool:
    """A repo post needs an actual GitHub repo, not just a news story that mentions one."""
    return it.kind == "repo" and bool(it.extra.get("full_name"))
