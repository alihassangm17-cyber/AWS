from .permissions import CAPABILITIES, request_can


def institution(request):
    inst = getattr(request, "institution", None)
    if inst is None:
        return {"institution": None, "can": {}}
    return {
        "institution": inst,
        "role": getattr(request, "role", None),
        "can": {k.replace(".", "_"): request_can(request, k) for k in CAPABILITIES},
    }
