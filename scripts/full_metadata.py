from copy import deepcopy

from fontTools.otlLib.builder import buildStatTable
from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables._f_v_a_r import NamedInstance

MONGDOL_COPYRIGHT = "Copyright (c) 2026, Mongdol contributors."
OFL_URL = "https://openfontlicense.org/open-font-license-official-text/"
OFL_TEXT = "This Font Software is licensed under the SIL Open Font License, Version 1.1."
FAMILY_NAMES = ((3, 1, 0x0409, "Mongdol"), (3, 1, 0x0412, "몽돌"), (1, 0, 0, "Mongdol"))
STYLE_IDS = (1, 2, 3, 4, 6, 16, 17, 25)


def source_instances(font):
    return [(font["name"].getDebugName(instance.subfamilyNameID), instance.coordinates["wght"])
            for instance in font["fvar"].instances]


def transplant_layout(font, source):
    old_axes = [axis.axisTag for axis in source["fvar"].axes]
    new_axes = [axis.axisTag for axis in font["fvar"].axes]
    for tag in ("GSUB", "GPOS", "GDEF"):
        if tag in source:
            font[tag] = deepcopy(source[tag])
    for tag in ("GSUB", "GPOS"):
        variations = getattr(font[tag].table, "FeatureVariations", None) if tag in font else None
        if variations:
            for record in variations.FeatureVariationRecord:
                for condition in record.ConditionSet.ConditionTable:
                    condition.AxisIndex = new_axes.index(old_axes[condition.AxisIndex])
    store = getattr(font["GDEF"].table, "VarStore", None) if "GDEF" in font else None
    if store:
        regions = store.VarRegionList
        for region in regions.Region:
            axes = dict(zip(old_axes, region.VarRegionAxis, strict=True))
            region.VarRegionAxis = [axes[tag] if tag in axes else otTables.VarRegionAxis()
                                    for tag in new_axes]
            for tag, axis in zip(new_axes, region.VarRegionAxis, strict=True):
                if tag not in old_axes:
                    axis.StartCoord = axis.PeakCoord = axis.EndCoord = 0.0
        regions.RegionAxisCount = len(new_axes)


def write_style_names(font, style, suffix, ps_family):
    names = font["name"]
    ps_name = f"{ps_family}-{style}"
    for name_id in STYLE_IDS:
        names.removeNames(nameID=name_id)
    for platform, encoding, language, family in FAMILY_NAMES:
        family += suffix
        legacy = style in ("Regular", "Bold")
        legacy_family = family if legacy else f"{family} {style}"
        full = family if style == "Regular" else f"{family} {style}"
        values = {1: legacy_family, 2: style if legacy else "Regular", 3: f"1.000;MGDL;{ps_name}",
                  4: full, 6: ps_name, 16: family, 17: style, 25: ps_family}
        for name_id, value in values.items():
            names.setName(value, name_id, platform, encoding, language)


def set_style_names(font, style, rond=100, variable=False):
    suffix = f" R{rond} Variable" if variable else ("" if rond == 100 else f" R{rond}")
    ps_family = f"MongdolR{rond}Variable" if variable else ("Mongdol" if rond == 100 else f"MongdolR{rond}")
    write_style_names(font, style, suffix, ps_family)


def set_weight_variable_names(font, weight):
    write_style_names(font, "Regular", f" W{weight} Variable", f"MongdolW{weight}Variable")


def name_variable(font, source):
    names = font["name"]
    for name_id in (5, 8, 10, 11, 13, 14):
        names.removeNames(nameID=name_id)
    for name in names.names:
        if name.nameID == 0:
            name.string = f"{name.toUnicode()}\n{MONGDOL_COPYRIGHT}"
    for platform, encoding, language, _ in FAMILY_NAMES:
        desc = ("Pretendard를 바탕으로 모서리를 둥글린 글꼴" if language == 0x0412
                else "A rounded modification of Pretendard.")
        for name_id, value in {5: "Version 1.000", 8: "Mongdol contributors", 10: desc,
                               11: "https://github.com/eiaserinnys/mongdol",
                               13: OFL_TEXT, 14: OFL_URL}.items():
            names.setName(value, name_id, platform, encoding, language)
    for name in list(names.names):
        if name.nameID >= 256 and "pretendard" in name.toUnicode().casefold():
            names.removeNames(nameID=name.nameID)
    set_style_names(font, "Regular")
    font["head"].fontRevision = 1.0
    font["OS/2"].achVendID = "MGDL"
    instances = source_instances(source)
    font["fvar"].instances = []
    for style, weight in instances:
        instance = NamedInstance()
        instance.subfamilyNameID = names.addName(style)
        instance.postscriptNameID = names.addName(f"Mongdol-{style}")
        instance.coordinates = {"wght": weight, "ROND": 100}
        font["fvar"].instances.append(instance)
    buildStatTable(font, [
        dict(tag="wght", name="Weight",
             values=[dict(value=weight, name=style, flags=2 if weight == 400 else 0)
                     for style, weight in instances]),
        dict(tag="ROND", name="Roundness",
             values=[dict(value=value, name=name, flags=2 if value == 100 else 0)
                     for value, name in ((0, "Sharp"), (50, "Soft"), (100, "Round"))]),
    ])
