"""Private-stage Y1. Inputs include only received arguments, no population targets."""


def evolve(prior, trust, weight, same, cross, base, fixed):
    direction = 1 if prior > 6000 else -1 if prior < 4000 else 0
    amount = trust * weight * 600 * same // 100000000 // max(1, same + cross)
    return prior if fixed else min(10000, max(0, prior + base + direction * amount))
