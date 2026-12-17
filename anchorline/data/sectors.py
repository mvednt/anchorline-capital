"""Turning a filer's SIC code into a sector, so the mandate's sector limits bite.

The gate carried two mandate fields it could not police -- ``max_sector_pct``
and ``banned_sectors`` -- because nothing in the pilot knew what business a
company was in. Alpaca's asset listing has no sector field. That mattered more
than a missing nicety: both fields are mutable by email (R12), so Karthik could
have written "no more than 30% in one sector", had the change accepted,
recorded and acknowledged, and still watched the book concentrate. A rule that
is accepted and then ignored is worse than one that was never offered.

The SEC already knows. Every filer carries a Standard Industrial
Classification code, and the pilot is already an EDGAR client with a
User-Agent the SEC accepts, so the classification costs one extra request per
symbol, once, and no new dependency, key or vendor.

SIC is a 1930s scheme and it shows -- Palo Alto Networks files as "Computer
Peripheral Equipment", a cybersecurity company wearing the label of a company
that makes printers. What saves it here is that the mandate does not need
*correct* sectors so much as *stable, honest, consistent* ones: a cap exists to
stop the book quietly becoming one bet, and SIC groups correlated businesses
together well enough to do that. Where it is coarse it is coarse in public,
which is the next best thing to being right.

The mapping below is this module's own judgement, not the SEC's. The SEC's own
divisions are far too coarse to be useful -- "Manufacturing" is a single
division spanning 2000-3999, which would put a drugmaker, a car plant and a
semiconductor fab in one bucket and make a 30% cap meaningless. So four-digit
codes are folded into the eleven sectors people actually reason about, with
the longest matching prefix winning. Every override below exists because the
two-digit group it sits in would otherwise be wrong in a way that matters.

Nothing here touches the network or the database. Given a code it returns the
same answer forever, which is what makes it testable and what makes a decision
explainable six weeks later.
"""

from __future__ import annotations

UNCLASSIFIED = "unclassified"

TECHNOLOGY = "technology"
HEALTH_CARE = "health care"
FINANCIALS = "financials"
ENERGY = "energy"
MATERIALS = "materials"
INDUSTRIALS = "industrials"
CONSUMER_DISCRETIONARY = "consumer discretionary"
CONSUMER_STAPLES = "consumer staples"
COMMUNICATION_SERVICES = "communication services"
UTILITIES = "utilities"
REAL_ESTATE = "real estate"

SECTORS: tuple[str, ...] = (
    TECHNOLOGY,
    HEALTH_CARE,
    FINANCIALS,
    ENERGY,
    MATERIALS,
    INDUSTRIALS,
    CONSUMER_DISCRETIONARY,
    CONSUMER_STAPLES,
    COMMUNICATION_SERVICES,
    UTILITIES,
    REAL_ESTATE,
    UNCLASSIFIED,
)

# Longest prefix wins, so a three- or four-digit entry overrides the two-digit
# group it sits inside. Read the overrides as "this group is mostly X, except
# for these, which are plainly Y".
_BY_PREFIX: dict[str, str] = {
    # -- agriculture, forestry, fishing ----------------------------------
    "01": CONSUMER_STAPLES,          # agricultural production, crops
    "02": CONSUMER_STAPLES,          # agricultural production, livestock
    "07": CONSUMER_STAPLES,          # agricultural services
    "08": MATERIALS,                 # forestry
    "09": CONSUMER_STAPLES,          # fishing, hunting, trapping

    # -- mining ------------------------------------------------------------
    "10": MATERIALS,                 # metal mining
    "12": ENERGY,                    # coal mining
    "13": ENERGY,                    # oil and gas extraction
    "14": MATERIALS,                 # nonmetallic minerals

    # -- construction -------------------------------------------------------
    "15": INDUSTRIALS,
    "16": INDUSTRIALS,
    "17": INDUSTRIALS,

    # -- manufacturing ------------------------------------------------------
    # The division the SEC lumps into one bucket, and the reason this table
    # exists at all.
    "20": CONSUMER_STAPLES,          # food and kindred products
    "21": CONSUMER_STAPLES,          # tobacco
    "22": CONSUMER_DISCRETIONARY,    # textile mill products
    "23": CONSUMER_DISCRETIONARY,    # apparel
    "24": INDUSTRIALS,               # lumber and wood
    "25": CONSUMER_DISCRETIONARY,    # furniture and fixtures
    "26": MATERIALS,                 # paper
    "27": COMMUNICATION_SERVICES,    # printing and publishing
    "28": MATERIALS,                 # chemicals
    "283": HEALTH_CARE,              #   ... except drugs and biologics
    "29": ENERGY,                    # petroleum refining
    "30": MATERIALS,                 # rubber and plastics
    "31": CONSUMER_DISCRETIONARY,    # leather
    "32": MATERIALS,                 # stone, clay, glass, concrete
    "33": MATERIALS,                 # primary metal industries
    "34": INDUSTRIALS,               # fabricated metal products
    "35": INDUSTRIALS,               # industrial and commercial machinery
    "357": TECHNOLOGY,               #   ... except computer and office equipment
    "36": TECHNOLOGY,                # electronic and electrical equipment
    "37": INDUSTRIALS,               # transportation equipment (aircraft, rail, ships)
    "371": CONSUMER_DISCRETIONARY,   #   ... except motor vehicles and bodies
    "38": TECHNOLOGY,                # measuring and analysing instruments
    "384": HEALTH_CARE,              #   ... except surgical and medical instruments
    "385": HEALTH_CARE,              #   ... and ophthalmic goods
    "39": CONSUMER_DISCRETIONARY,    # miscellaneous manufacturing

    # -- transportation, communications, utilities --------------------------
    "40": INDUSTRIALS,               # railroads
    "41": INDUSTRIALS,               # local and interurban transit
    "42": INDUSTRIALS,               # trucking and warehousing
    "44": INDUSTRIALS,               # water transportation
    "45": INDUSTRIALS,               # air transportation
    "46": ENERGY,                    # pipelines, except natural gas
    "47": INDUSTRIALS,               # transportation services
    "48": COMMUNICATION_SERVICES,    # communications
    "49": UTILITIES,                 # electric, gas and sanitary services

    # -- wholesale and retail trade -----------------------------------------
    "50": INDUSTRIALS,               # wholesale, durable goods
    "51": INDUSTRIALS,               # wholesale, nondurable goods
    "512": HEALTH_CARE,              #   ... except drugs and druggists' sundries
    "514": CONSUMER_STAPLES,         #   ... and groceries
    "52": CONSUMER_DISCRETIONARY,    # building materials and garden supply
    "53": CONSUMER_DISCRETIONARY,    # general merchandise stores
    "54": CONSUMER_STAPLES,          # food stores
    "55": CONSUMER_DISCRETIONARY,    # automotive dealers and service stations
    "56": CONSUMER_DISCRETIONARY,    # apparel and accessory stores
    "57": CONSUMER_DISCRETIONARY,    # furniture and home furnishings stores
    "58": CONSUMER_DISCRETIONARY,    # eating and drinking places
    "59": CONSUMER_DISCRETIONARY,    # miscellaneous retail
    "591": CONSUMER_STAPLES,         #   ... except drug stores

    # -- finance, insurance, real estate ------------------------------------
    "60": FINANCIALS,                # depository institutions
    "61": FINANCIALS,                # non-depository credit institutions
    "62": FINANCIALS,                # security and commodity brokers
    "63": FINANCIALS,                # insurance carriers
    "64": FINANCIALS,                # insurance agents and brokers
    "65": REAL_ESTATE,               # real estate
    "67": FINANCIALS,                # holding and other investment offices
    "6798": REAL_ESTATE,             #   ... except real estate investment trusts

    # -- services ------------------------------------------------------------
    "70": CONSUMER_DISCRETIONARY,    # hotels and lodging
    "72": CONSUMER_DISCRETIONARY,    # personal services
    "73": INDUSTRIALS,               # business services
    "731": COMMUNICATION_SERVICES,   #   ... except advertising
    "737": TECHNOLOGY,               #   ... and computer programming and software
    "75": CONSUMER_DISCRETIONARY,    # automotive repair and services
    "76": CONSUMER_DISCRETIONARY,    # miscellaneous repair services
    "78": COMMUNICATION_SERVICES,    # motion pictures
    "79": COMMUNICATION_SERVICES,    # amusement and recreation
    "80": HEALTH_CARE,               # health services
    "81": INDUSTRIALS,               # legal services
    "82": CONSUMER_DISCRETIONARY,    # educational services
    "83": HEALTH_CARE,               # social services
    "86": INDUSTRIALS,               # membership organisations
    "87": INDUSTRIALS,               # engineering, accounting, research
    "8731": HEALTH_CARE,             #   ... except commercial biological research
    "89": INDUSTRIALS,               # miscellaneous services
}


def sector_for_sic(sic: str | int | None) -> str:
    """The sector a SIC code belongs to, or ``unclassified``.

    Unknown is a real answer and is returned as one. A symbol the SEC does not
    classify -- a foreign private issuer, a blank-cheque shell, code 9995 for
    "non-classifiable establishments" -- must not be quietly dropped into some
    convenient bucket, because that would understate concentration in whichever
    bucket it landed in. ``unclassified`` is itself capped by the gate, so
    unknown stays conservative rather than unlimited.
    """
    if sic is None:
        return UNCLASSIFIED

    digits = "".join(ch for ch in str(sic) if ch.isdigit())
    if not digits:
        return UNCLASSIFIED

    # SIC is four digits; pad a short code rather than guess at its group, so
    # "73" arrives as 7300 and matches the business-services prefix.
    digits = digits[:4].ljust(4, "0")

    for width in (4, 3, 2):
        found = _BY_PREFIX.get(digits[:width])
        if found:
            return found
    return UNCLASSIFIED


def exposure_by_sector(
    positions: dict[str, float], sectors: dict[str, str]
) -> dict[str, float]:
    """Market value held in each sector.

    A symbol with no known sector counts towards ``unclassified`` rather than
    being skipped. Skipping it would let an unlimited amount of the book hide
    in the gap between "we hold this" and "we know what this is".
    """
    out: dict[str, float] = {}
    for symbol, value in positions.items():
        sector = sectors.get(symbol.upper()) or UNCLASSIFIED
        out[sector] = out.get(sector, 0.0) + float(value)
    return out


def normalise_sector(name: str) -> str:
    """A mandate written by a human, matched against the names used here.

    Karthik types "Tech", "tech", "Technology" or "TECHNOLOGY" and means the
    same thing every time. An email that bans a sector and silently matches
    nothing is the failure this whole module exists to prevent, so the
    comparison is case- and space-insensitive and understands the handful of
    short forms a person actually writes.
    """
    key = " ".join(str(name).strip().lower().replace("_", " ").replace("-", " ").split())
    aliases = {
        "tech": TECHNOLOGY,
        "it": TECHNOLOGY,
        "information technology": TECHNOLOGY,
        "healthcare": HEALTH_CARE,
        "health": HEALTH_CARE,
        "pharma": HEALTH_CARE,
        "biotech": HEALTH_CARE,
        "financial": FINANCIALS,
        "financial services": FINANCIALS,
        "finance": FINANCIALS,
        "banks": FINANCIALS,
        "oil": ENERGY,
        "oil and gas": ENERGY,
        "industrial": INDUSTRIALS,
        "consumer cyclical": CONSUMER_DISCRETIONARY,
        "consumer discretionary": CONSUMER_DISCRETIONARY,
        "consumer defensive": CONSUMER_STAPLES,
        "staples": CONSUMER_STAPLES,
        "telecom": COMMUNICATION_SERVICES,
        "telecoms": COMMUNICATION_SERVICES,
        "media": COMMUNICATION_SERVICES,
        "comms": COMMUNICATION_SERVICES,
        "communications": COMMUNICATION_SERVICES,
        "utility": UTILITIES,
        "reits": REAL_ESTATE,
        "property": REAL_ESTATE,
    }
    return aliases.get(key, key)
