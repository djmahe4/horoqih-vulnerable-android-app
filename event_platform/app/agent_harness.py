import os


def run_agent_harness(*args: object, **kwargs: object) -> None:
    if os.environ.get("AGENT_HARNESS_ENABLED", "false").strip().lower() not in {
        "1",
        "true",
        "yes",
    }:
        raise NotImplementedError("The agent harness is disabled in V1.")
    raise NotImplementedError("The agent harness has no V1 implementation.")
