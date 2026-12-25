"""ISO 3166-1 country table (alpha-3, alpha-2, English short name) for
sources that list countries by name or by alpha-3 code."""
from __future__ import annotations

import re
import unicodedata

_TABLE = """
AFG:AF:Afghanistan|ALB:AL:Albania|DZA:DZ:Algeria|ASM:AS:American Samoa|AND:AD:Andorra|AGO:AO:Angola|
AIA:AI:Anguilla|ATG:AG:Antigua and Barbuda|ARG:AR:Argentina|ARM:AM:Armenia|ABW:AW:Aruba|AUS:AU:Australia|
AUT:AT:Austria|AZE:AZ:Azerbaijan|BHS:BS:Bahamas|BHR:BH:Bahrain|BGD:BD:Bangladesh|BRB:BB:Barbados|
BLR:BY:Belarus|BEL:BE:Belgium|BLZ:BZ:Belize|BEN:BJ:Benin|BMU:BM:Bermuda|BTN:BT:Bhutan|BOL:BO:Bolivia|
BIH:BA:Bosnia and Herzegovina|BWA:BW:Botswana|BRA:BR:Brazil|VGB:VG:British Virgin Islands|BRN:BN:Brunei|
BGR:BG:Bulgaria|BFA:BF:Burkina Faso|BDI:BI:Burundi|CPV:CV:Cabo Verde|KHM:KH:Cambodia|CMR:CM:Cameroon|
CAN:CA:Canada|CYM:KY:Cayman Islands|CAF:CF:Central African Republic|TCD:TD:Chad|CHL:CL:Chile|CHN:CN:China|
COL:CO:Colombia|COM:KM:Comoros|COD:CD:Congo, Dem. Rep.|COG:CG:Congo, Rep.|CRI:CR:Costa Rica|
CIV:CI:Cote d'Ivoire|HRV:HR:Croatia|CUB:CU:Cuba|CUW:CW:Curacao|CYP:CY:Cyprus|CZE:CZ:Czechia|
DNK:DK:Denmark|DJI:DJ:Djibouti|DMA:DM:Dominica|DOM:DO:Dominican Republic|ECU:EC:Ecuador|
EGY:EG:Egypt, Arab Rep.|SLV:SV:El Salvador|GNQ:GQ:Equatorial Guinea|ERI:ER:Eritrea|EST:EE:Estonia|
SWZ:SZ:Eswatini|ETH:ET:Ethiopia|FRO:FO:Faroe Islands|FJI:FJ:Fiji|FIN:FI:Finland|FRA:FR:France|
PYF:PF:French Polynesia|GAB:GA:Gabon|GMB:GM:Gambia, The|GEO:GE:Georgia|DEU:DE:Germany|GHA:GH:Ghana|
GIB:GI:Gibraltar|GRC:GR:Greece|GRL:GL:Greenland|GRD:GD:Grenada|GUM:GU:Guam|GTM:GT:Guatemala|
GIN:GN:Guinea|GNB:GW:Guinea-Bissau|GUY:GY:Guyana|HTI:HT:Haiti|HND:HN:Honduras|HKG:HK:Hong Kong SAR, China|
HUN:HU:Hungary|ISL:IS:Iceland|IND:IN:India|IDN:ID:Indonesia|IRN:IR:Iran, Islamic Rep.|IRQ:IQ:Iraq|
IRL:IE:Ireland|IMN:IM:Isle of Man|ISR:IL:Israel|ITA:IT:Italy|JAM:JM:Jamaica|JPN:JP:Japan|JOR:JO:Jordan|
KAZ:KZ:Kazakhstan|KEN:KE:Kenya|KIR:KI:Kiribati|PRK:KP:Korea, Dem. People's Rep.|KOR:KR:Korea, Rep.|
XKX:XK:Kosovo|KWT:KW:Kuwait|KGZ:KG:Kyrgyz Republic|LAO:LA:Lao PDR|LVA:LV:Latvia|LBN:LB:Lebanon|
LSO:LS:Lesotho|LBR:LR:Liberia|LBY:LY:Libya|LIE:LI:Liechtenstein|LTU:LT:Lithuania|LUX:LU:Luxembourg|
MAC:MO:Macao SAR, China|MDG:MG:Madagascar|MWI:MW:Malawi|MYS:MY:Malaysia|MDV:MV:Maldives|MLI:ML:Mali|
MLT:MT:Malta|MHL:MH:Marshall Islands|MRT:MR:Mauritania|MUS:MU:Mauritius|MEX:MX:Mexico|
FSM:FM:Micronesia, Fed. Sts.|MDA:MD:Moldova|MCO:MC:Monaco|MNG:MN:Mongolia|MNE:ME:Montenegro|
MAR:MA:Morocco|MOZ:MZ:Mozambique|MMR:MM:Myanmar|NAM:NA:Namibia|NRU:NR:Nauru|NPL:NP:Nepal|
NLD:NL:Netherlands|NCL:NC:New Caledonia|NZL:NZ:New Zealand|NIC:NI:Nicaragua|NER:NE:Niger|
NGA:NG:Nigeria|MKD:MK:North Macedonia|MNP:MP:Northern Mariana Islands|NOR:NO:Norway|OMN:OM:Oman|
PAK:PK:Pakistan|PLW:PW:Palau|PAN:PA:Panama|PNG:PG:Papua New Guinea|PRY:PY:Paraguay|PER:PE:Peru|
PHL:PH:Philippines|POL:PL:Poland|PRT:PT:Portugal|PRI:PR:Puerto Rico|QAT:QA:Qatar|ROU:RO:Romania|
RUS:RU:Russian Federation|RWA:RW:Rwanda|WSM:WS:Samoa|SMR:SM:San Marino|STP:ST:Sao Tome and Principe|
SAU:SA:Saudi Arabia|SEN:SN:Senegal|SRB:RS:Serbia|SYC:SC:Seychelles|SLE:SL:Sierra Leone|SGP:SG:Singapore|
SXM:SX:Sint Maarten (Dutch part)|SVK:SK:Slovak Republic|SVN:SI:Slovenia|SLB:SB:Solomon Islands|
SOM:SO:Somalia|ZAF:ZA:South Africa|SSD:SS:South Sudan|ESP:ES:Spain|LKA:LK:Sri Lanka|KNA:KN:St. Kitts and Nevis|
LCA:LC:St. Lucia|MAF:MF:St. Martin (French part)|VCT:VC:St. Vincent and the Grenadines|SDN:SD:Sudan|
SUR:SR:Suriname|SWE:SE:Sweden|CHE:CH:Switzerland|SYR:SY:Syrian Arab Republic|TWN:TW:Taiwan, China|
TJK:TJ:Tajikistan|TZA:TZ:Tanzania|THA:TH:Thailand|TLS:TL:Timor-Leste|TGO:TG:Togo|TON:TO:Tonga|
TTO:TT:Trinidad and Tobago|TUN:TN:Tunisia|TUR:TR:Turkiye|TKM:TM:Turkmenistan|TCA:TC:Turks and Caicos Islands|
TUV:TV:Tuvalu|UGA:UG:Uganda|UKR:UA:Ukraine|ARE:AE:United Arab Emirates|GBR:GB:United Kingdom|
USA:US:United States|URY:UY:Uruguay|UZB:UZ:Uzbekistan|VUT:VU:Vanuatu|VEN:VE:Venezuela, RB|VNM:VN:Viet Nam|
VIR:VI:Virgin Islands (U.S.)|PSE:PS:West Bank and Gaza|YEM:YE:Yemen, Rep.|ZMB:ZM:Zambia|ZWE:ZW:Zimbabwe
"""
def _fold(text: str) -> str:
    plain = unicodedata.normalize('NFKD', str(text)).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '', plain.lower())


ALPHA3 = {}
NAMES = {}
for _e in _TABLE.replace('\n', '').split('|'):
    _e = _e.strip()
    if not _e:
        continue
    _a3, _a2, _name = _e.split(':', 2)
    ALPHA3[_a3] = _a2
    NAMES[_fold(_name)] = _a2
ALPHA2 = frozenset(ALPHA3.values())
_ALIASES = {'russia': 'RU', 'southkorea': 'KR', 'northkorea': 'KP', 'vietnam': 'VN', 'czechrepublic': 'CZ',
            'slovakia': 'SK', 'turkey': 'TR', 'egypt': 'EG', 'iran': 'IR', 'laos': 'LA', 'syria': 'SY',
            'venezuela': 'VE', 'yemen': 'YE', 'hongkong': 'HK', 'macau': 'MO', 'gambia': 'GM',
            'kyrgyzstan': 'KG', 'bahamas': 'BS', 'unitedstatesofamerica': 'US', 'capeverde': 'CV',
            'congodemocraticrepublic': 'CD', 'congorepublic': 'CG', 'micronesia': 'FM', 'brunei darussalam': 'BN',
            'bruneidarussalam': 'BN', 'cotedivoire': 'CI', 'ivorycoast': 'CI', 'swaziland': 'SZ',
            'burma': 'MM', 'eastimor': 'TL', 'macedonia': 'MK', 'taiwan': 'TW', 'palestine': 'PS'}


def to_alpha2(code_or_name) -> str:
    """ISO alpha-2 of a country given as alpha-2, alpha-3 or English name;
    '' when unknown."""
    s = str(code_or_name or '').strip()
    if not s:
        return ''
    up = s.upper()
    if len(s) == 3 and up in ALPHA3:
        return ALPHA3[up]
    if len(s) == 2 and up in ALPHA2:
        return up
    key = _fold(s)
    return NAMES.get(key) or _ALIASES.get(key, '')
