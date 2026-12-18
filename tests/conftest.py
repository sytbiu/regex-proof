import random

import pytest

from regex_proof import engines

needs_node = pytest.mark.skipif(engines.node_path() is None, reason="Node is not installed")


def random_strings(alphabet: str, count: int, seed: int, max_len: int = 6) -> list[str]:
    rng = random.Random(seed)
    return [""] + ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, max_len)))
                   for _ in range(count)]
