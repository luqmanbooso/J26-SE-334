"""One name for a C1 fault, shared by C2's trigger, C3's verdict and C4's trace."""


def perturbation_id(event):
    """`CATEGORY:ACTION(parameters)@epoch_ms` for an entry of C1's event log."""
    params = ", ".join(f"{k}={v}" for k, v in (event.get("parameters") or {}).items()
                       if isinstance(v, (str, int, float, bool)))
    return f"{event['category']}:{event['action']}({params})@{event['epoch_ms']}"
