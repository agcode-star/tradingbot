'''def get_fo_symbols(kite) -> list[str]:
    """
    Fetch F&O stock symbols from Kite instruments.
    Returns unique underlying stock symbols.
    """

    instruments = kite.instruments("NFO")

    symbols = set()

    for inst in instruments:
        if inst.get("segment") == "NFO-FUT":
            name = inst.get("name")

            # Filter invalid names
            if name and name.isalpha():
                symbols.add(name.upper())

    return sorted(symbols) '''

