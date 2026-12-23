from mf2_write import FIELDS


def convert(obj,state,actor,user):
    if not all(key in obj for key in FIELDS):
        raise ValueError('独自7項目JSONLの必須項目が不足しています')
    yield dict(obj)  # preserve actor, timestamp and unknown extension fields
