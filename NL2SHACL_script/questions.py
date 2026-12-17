"""The twenty validation questions (final wording, numbering 1-20), the expected result written down for each,
and one hand-readable SPARQL reference query per question. Every query returns the violating nodes as ?n.
{G} is the instance graph and {S} the ontology graph."""

SCHEMA = "CMPO_V2_682677"      # the workspace of the study; runs on other graphs cannot be compared

QUESTIONS = [
    "Does every observation have exactly one sosa:observedProperty?",
    "Is every observed property a declared cmpo:CMPParameter subclass?",
    "Is every sosa:hasSimpleResult typed as xsd:float?",
    "Does sosa:resultTime follow the same order as cmpo:rawTimestamp?",
    "Does the observation's wafer equal the input wafer of its step?",
    "Is every stage label either A or B?",
    "Is every wafer ID unique?",
    "Does machineDataId equal the chamber number?",
    "Is every average removal rate within 50–170 nm/min?",
    "Does any usage counter decrease within a step?",
    "Is DressingWaterStatus only 0 or 1?",
    "Is every slurry pH value within 0–14?",
    "Is every zeta potential value below −30 mV?",
    "Does every observation carry a sosa:resultTime?",
    "Is every cleanroom temperature value within 21.5–22.5 °C?",
    "Is every WaferToWaferUniformity observation attached to a cmpo:Lot?",
    "Does the observation's tool match the step's executedOn tool?",
    "Is every chamber linked to its tool by cmpo:hasToolComponent?",
    "Does every polishing step have its sensor time series?",
    "Is every RetainingRingPressure value at or below 1,000 psi?",
]
EXPECTED = {q: ("pass" if q <= 13 else "fail") for q in range(1, 21)}

PREFIXES = """PREFIX cmpo: <https://vsr.informatik.tu-chemnitz.de/ontologies/cmpo#>
PREFIX sosa: <http://www.w3.org/ns/sosa/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""


def _value(prop, bad):
    return ("SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation ; sosa:observedProperty cmpo:%s ; "
            "sosa:hasSimpleResult ?v } FILTER(%s) }" % (prop, bad))


QUERIES = {
    1: "SELECT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation . OPTIONAL { ?n sosa:observedProperty ?p } } } "
       "GROUP BY ?n HAVING (COUNT(DISTINCT ?p) != 1)",
    2: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation ; sosa:observedProperty ?p } "
       "FILTER NOT EXISTS { GRAPH <{S}> { ?p rdfs:subClassOf+ cmpo:CMPParameter } } }",
    3: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n sosa:hasSimpleResult ?v } FILTER(DATATYPE(?v) != xsd:float) }",
    # resultTime must be the raw timestamp cut to whole seconds; if that holds everywhere, the order is the same.
    # All result times lie in April 1985, and 481593600 is 1985-04-06T00:00:00Z in seconds since 1970.
    4: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n cmpo:rawTimestamp ?r ; sosa:resultTime ?t } "
       "FILTER(YEAR(?t) != 1985 || MONTH(?t) != 4 || FLOOR(?r) != 481593600 + (DAY(?t) - 6) * 86400 + HOURS(?t) * 3600 + MINUTES(?t) * 60 + FLOOR(SECONDS(?t))) }",
    5: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation ; cmpo:duringStep ?s ; sosa:hasFeatureOfInterest ?w "
       "FILTER NOT EXISTS { ?s cmpo:hasInput ?w } } }",
    6: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:PolishingStep . OPTIONAL { ?n cmpo:stageLabel ?l } } "
       "FILTER(!BOUND(?l) || (STR(?l) != 'A' && STR(?l) != 'B')) }",
    7: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:Wafer ; cmpo:hasWaferId ?i . ?m a cmpo:Wafer ; cmpo:hasWaferId ?i } FILTER(?n != ?m) }",
    8: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n cmpo:machineDataId ?d ; cmpo:madeOnPlatform ?c . ?c a cmpo:Chamber ; cmpo:chamberNumber ?k } FILTER(?d != ?k) }",
    9: _value("AverageRemovalRate", "?v < 50 || ?v > 170"),
    # a counter decreases if a larger value was read before a smaller one (compared per distinct value)
    10: "SELECT DISTINCT ?n WHERE { "
        "{ SELECT ?s ?p ?v1 (MIN(?a1) AS ?first) WHERE { GRAPH <{G}> { ?m sosa:observedProperty ?p ; cmpo:duringStep ?s ; cmpo:rawTimestamp ?a1 ; sosa:hasSimpleResult ?v1 } "
        "FILTER(STRENDS(STR(?p), 'Usage')) } GROUP BY ?s ?p ?v1 } "
        "{ SELECT ?s ?p ?v2 (MAX(?a2) AS ?last) WHERE { GRAPH <{G}> { ?k sosa:observedProperty ?p ; cmpo:duringStep ?s ; cmpo:rawTimestamp ?a2 ; sosa:hasSimpleResult ?v2 } "
        "FILTER(STRENDS(STR(?p), 'Usage')) } GROUP BY ?s ?p ?v2 } "
        "FILTER(?v1 > ?v2 && ?first < ?last) "
        "GRAPH <{G}> { ?n sosa:observedProperty ?p ; cmpo:duringStep ?s ; cmpo:rawTimestamp ?last ; sosa:hasSimpleResult ?v2 } }",
    11: _value("DressingWaterStatus", "?v != 0 && ?v != 1"),
    12: _value("SlurryPH", "?v < 0 || ?v > 14"),
    13: _value("ZetaPotential", "?v >= -30"),
    14: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation FILTER NOT EXISTS { ?n sosa:resultTime ?t } } }",
    15: _value("CleanroomTemperature", "?v < 21.5 || ?v > 22.5"),
    16: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation ; sosa:observedProperty cmpo:WaferToWaferUniformity "
        "FILTER NOT EXISTS { ?n ?link ?lot . ?lot a cmpo:Lot } } }",
    17: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:CMPObservation ; cmpo:madeOnPlatform ?t ; cmpo:duringStep ?s . ?t a cmpo:Tool . ?s cmpo:executedOn ?e } FILTER(?t != ?e) }",
    18: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:Chamber FILTER NOT EXISTS { ?t a cmpo:Tool ; cmpo:hasToolComponent ?n } } }",
    19: "SELECT DISTINCT ?n WHERE { GRAPH <{G}> { ?n a cmpo:PolishingStep FILTER NOT EXISTS { ?o cmpo:duringStep ?n ; cmpo:rawTimestamp ?t } } }",
    20: _value("RetainingRingPressure", "?v > 1000"),
}

# The nodes each question is about (the denominator in the result table).
_OBS = "?n a cmpo:CMPObservation"
SCOPE = {1: _OBS, 2: _OBS, 3: "?n sosa:hasSimpleResult ?v", 4: "?n cmpo:rawTimestamp ?r ; sosa:resultTime ?t",
         5: _OBS + " ; cmpo:duringStep ?s ; sosa:hasFeatureOfInterest ?w", 6: "?n a cmpo:PolishingStep", 7: "?n a cmpo:Wafer",
         8: "?n cmpo:machineDataId ?d", 10: "?n sosa:observedProperty ?p FILTER(STRENDS(STR(?p), 'Usage'))",
         14: _OBS, 17: _OBS + " ; cmpo:duringStep ?s", 18: "?n a cmpo:Chamber", 19: "?n a cmpo:PolishingStep"}
for _q, _p in {9: "AverageRemovalRate", 11: "DressingWaterStatus", 12: "SlurryPH", 13: "ZetaPotential", 15: "CleanroomTemperature",
               16: "WaferToWaferUniformity", 20: "RetainingRingPressure"}.items():
    SCOPE[_q] = f"?n sosa:observedProperty cmpo:{_p}"
