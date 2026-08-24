import os
from pathlib import Path

# The only environment reads in this file. Everything else here is a constant, and that is
# deliberate: a value that can differ between two deployments is a value that can differ
# between a bug report and a reproduction. These are the exceptions -- deployment-shaped
# settings (which model, what quota, is there TLS) that must change without a code change.
#
# Read at IMPORT, not at call time, unlike the API keys in llm.py and ferc_client.py. That
# is a real difference and RUNBOOK section 1 must say so: nothing loads .env for you, so an
# env var set after uvicorn started has no effect until a restart.
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    return raw.strip() if raw and raw.strip() else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        # Loud, not silent. A typo'd quota that quietly reverts to the default is how a
        # deployment ends up with a limit nobody chose.
        raise RuntimeError(f"{name}={raw!r} is not an integer")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    # Loud, not silent -- the same reasoning _env_int gives above, and the same reason. Before
    # this, ANY unrecognised value fell through to False: `ZLCG_FERC_ENABLED=y` silently
    # disabled FERC, and `ZLCG_SESSION_COOKIE_SECURE=enabled` silently shipped a session
    # cookie without Secure over TLS. Both look identical to a working deployment.
    raise RuntimeError(f"{name}={raw!r} is not a boolean -- use one of {sorted(_TRUE | _FALSE)}")


# (rank, symbol, name, GICS sector)
UNIVERSE = [
    (1, 'AAPL', 'Apple Inc', 'Information Technology'),
    (2, 'NVDA', 'NVIDIA Corp', 'Information Technology'),
    (3, 'MSFT', 'Microsoft', 'Information Technology'),
    (4, 'AMZN', 'Amazon.com', 'Consumer Discretionary'),
    (5, 'GOOGL', 'Alphabet Inc', 'Communication Services'),
    (6, 'META', 'Meta Platforms', 'Communication Services'),
    (7, 'TSLA', 'Tesla Inc', 'Consumer Discretionary'),
    (8, 'LLY', 'Eli Lilly', 'Health Care'),
    (9, 'JPM', 'JPMorgan Chase', 'Financials'),
    (10, 'V', 'Visa Inc', 'Financials'),
    (11, 'TSM', 'Taiwan Semicond', 'Information Technology'),
    (12, 'WMT', 'Walmart Inc', 'Consumer Staples'),
    (13, 'AVGO', 'Broadcom Inc', 'Information Technology'),
    (14, 'COST', 'Costco Wholesale', 'Consumer Staples'),
    (15, 'MA', 'Mastercard', 'Financials'),
    (16, 'NFLX', 'Netflix Inc', 'Communication Services'),
    (17, 'XOM', 'Exxon Mobil', 'Energy'),
    (18, 'ORCL', 'Oracle Corp', 'Information Technology'),
    (19, 'AMD', 'Adv Micro Dev', 'Information Technology'),
    (20, 'GS', 'Goldman Sachs', 'Financials'),
    (21, 'BAC', 'Bank of America', 'Financials'),
    (22, 'JNJ', 'Johnson & Johnson', 'Health Care'),
    (23, 'ABBV', 'AbbVie Inc', 'Health Care'),
    (24, 'CVX', 'Chevron Corp', 'Energy'),
    (25, 'CRM', 'Salesforce', 'Information Technology'),
    (26, 'KO', 'Coca-Cola Co', 'Consumer Staples'),
    (27, 'WFC', 'Wells Fargo', 'Financials'),
    (28, 'MRK', 'Merck & Co', 'Health Care'),
    (29, 'NEE', 'NextEra Energy', 'Utilities'),
    (30, 'PEP', 'PepsiCo Inc', 'Consumer Staples'),
    (31, 'PFE', 'Pfizer Inc', 'Health Care'),
    (32, 'UNH', 'UnitedHealth Grp', 'Health Care'),
    (33, 'DIS', 'Walt Disney Co', 'Communication Services'),
    (34, 'INTC', 'Intel Corp', 'Information Technology'),
    (35, 'CSCO', 'Cisco Systems', 'Information Technology'),
    (36, 'IBM', 'IBM Corp', 'Information Technology'),
    (37, 'TXN', 'Texas Instruments', 'Information Technology'),
    (38, 'SPGI', 'S&P Global', 'Financials'),
    (39, 'AMGN', 'Amgen Inc', 'Health Care'),
    (40, 'HON', 'Honeywell Intl', 'Industrials'),
    (41, 'RTX', 'RTX Corp', 'Industrials'),
    (42, 'UNP', 'Union Pacific', 'Industrials'),
    (43, 'BKNG', 'Booking Holdings', 'Consumer Discretionary'),
    (44, 'NOW', 'ServiceNow', 'Information Technology'),
    (45, 'SYK', 'Stryker Corp', 'Health Care'),
    (46, 'CME', 'CME Group', 'Financials'),
    (47, 'LRCX', 'Lam Research', 'Information Technology'),
    (48, 'AMAT', 'Applied Materials', 'Information Technology'),
    (49, 'GILD', 'Gilead Sciences', 'Health Care'),
    (50, 'ADI', 'Analog Devices', 'Information Technology'),
    (51, 'BX', 'Blackstone Inc', 'Financials'),
    (52, 'SCHW', 'Charles Schwab', 'Financials'),
    (53, 'C', 'Citigroup Inc', 'Financials'),
    (54, 'MS', 'Morgan Stanley', 'Financials'),
    (55, 'MO', 'Altria Group', 'Consumer Staples'),
    (56, 'T', 'AT&T Inc', 'Communication Services'),
    (57, 'VZ', 'Verizon Comms', 'Communication Services'),
    (58, 'CMCSA', 'Comcast Corp', 'Communication Services'),
    (59, 'TMO', 'Thermo Fisher', 'Health Care'),
    (60, 'DHR', 'Danaher Corp', 'Health Care'),
    (61, 'BMY', 'Bristol Myers', 'Health Care'),
    (62, 'ISRG', 'Intuitive Surgical', 'Health Care'),
    (63, 'CI', 'Cigna Group', 'Health Care'),
    (64, 'EQIX', 'Equinix Inc', 'Real Estate'),
    (65, 'MCO', "Moody's Corp", 'Financials'),
    (66, 'DE', 'Deere & Co', 'Industrials'),
    (67, 'CAT', 'Caterpillar', 'Industrials'),
    (68, 'MMM', '3M Company', 'Industrials'),
    (69, 'GE', 'GE Aerospace', 'Industrials'),
    (70, 'BA', 'Boeing Co', 'Industrials'),
    (71, 'REGN', 'Regeneron Pharma', 'Health Care'),
    (72, 'VRTX', 'Vertex Pharma', 'Health Care'),
    (73, 'PLD', 'Prologis', 'Real Estate'),
    (74, 'F', 'Ford Motor', 'Consumer Discretionary'),
    (75, 'GM', 'General Motors', 'Consumer Discretionary'),
    (76, 'UBER', 'Uber Technologies', 'Industrials'),
    (77, 'ABNB', 'Airbnb Inc', 'Consumer Discretionary'),
    (78, 'PLTR', 'Palantir Tech', 'Information Technology'),
    (79, 'SNOW', 'Snowflake Inc', 'Information Technology'),
    (80, 'COIN', 'Coinbase Global', 'Financials'),
    (81, 'XYZ', 'Block Inc', 'Financials'),
    (82, 'PYPL', 'PayPal Holdings', 'Financials'),
    (83, 'SHOP', 'Shopify Inc', 'Information Technology'),
    (84, 'NET', 'Cloudflare', 'Information Technology'),
    (85, 'CRWD', 'CrowdStrike', 'Information Technology'),
    (86, 'PANW', 'Palo Alto Ntwks', 'Information Technology'),
    (87, 'DDOG', 'Datadog Inc', 'Information Technology'),
    (88, 'ZS', 'Zscaler Inc', 'Information Technology'),
    (89, 'ARM', 'ARM Holdings', 'Information Technology'),
    (90, 'SMCI', 'Super Micro Comp', 'Information Technology'),
    (91, 'CEG', 'Constellation Enrg', 'Utilities'),
    (92, 'MDLZ', 'Mondelez Intl', 'Consumer Staples'),
    (93, 'SPCE', 'Virgin Galactic', 'Industrials'),
    (94, 'RIVN', 'Rivian Auto', 'Consumer Discretionary'),
    (95, 'NIO', 'NIO Inc', 'Consumer Discretionary'),
    (96, 'LCID', 'Lucid Group', 'Consumer Discretionary'),
    (97, 'RBLX', 'Roblox Corp', 'Communication Services'),
    (98, 'OKTA', 'Okta Inc', 'Information Technology'),
    (99, 'MPWR', 'Monolithic Power', 'Information Technology'),
    (100, 'PSA', 'Public Storage', 'Real Estate'),
    (101, 'A', 'Agilent Technologies', 'Health Care'),
    (102, 'ABT', 'Abbott Laboratories', 'Health Care'),
    (103, 'ACGL', 'Arch Capital Group', 'Financials'),
    (104, 'ACN', 'Accenture', 'Information Technology'),
    (105, 'ADBE', 'Adobe Inc.', 'Information Technology'),
    (106, 'ADM', 'Archer Daniels Midland', 'Consumer Staples'),
    (107, 'ADP', 'Automatic Data Processing', 'Industrials'),
    (108, 'ADSK', 'Autodesk', 'Information Technology'),
    (109, 'AEE', 'Ameren', 'Utilities'),
    (110, 'AEP', 'American Electric Power', 'Utilities'),
    (111, 'AES', 'AES Corporation', 'Utilities'),
    (112, 'AFL', 'Aflac', 'Financials'),
    (113, 'AIG', 'American International Group', 'Financials'),
    (114, 'AIZ', 'Assurant', 'Financials'),
    (115, 'AJG', 'Arthur J. Gallagher & Co.', 'Financials'),
    (116, 'AKAM', 'Akamai Technologies', 'Information Technology'),
    (117, 'ALB', 'Albemarle Corporation', 'Materials'),
    (118, 'ALGN', 'Align Technology', 'Health Care'),
    (119, 'ALL', 'Allstate', 'Financials'),
    (120, 'ALLE', 'Allegion', 'Industrials'),
    (121, 'AMCR', 'Amcor', 'Materials'),
    (122, 'AME', 'Ametek', 'Industrials'),
    (123, 'AMP', 'Ameriprise Financial', 'Financials'),
    (124, 'AMT', 'American Tower', 'Real Estate'),
    (125, 'ANET', 'Arista Networks', 'Information Technology'),
    (126, 'AON', 'Aon plc', 'Financials'),
    (127, 'AOS', 'A. O. Smith', 'Industrials'),
    (128, 'APA', 'APA Corporation', 'Energy'),
    (129, 'APD', 'Air Products', 'Materials'),
    (130, 'APH', 'Amphenol', 'Information Technology'),
    (131, 'APO', 'Apollo Global Management', 'Financials'),
    (132, 'APP', 'AppLovin', 'Information Technology'),
    (133, 'APTV', 'Aptiv', 'Consumer Discretionary'),
    (134, 'ARE', 'Alexandria Real Estate Equities', 'Real Estate'),
    (135, 'ARES', 'Ares Management', 'Financials'),
    (136, 'ATO', 'Atmos Energy', 'Utilities'),
    (137, 'AVB', 'AvalonBay Communities', 'Real Estate'),
    (138, 'AVY', 'Avery Dennison', 'Materials'),
    (139, 'AWK', 'American Water Works', 'Utilities'),
    (140, 'AXON', 'Axon Enterprise', 'Industrials'),
    (141, 'AXP', 'American Express', 'Financials'),
    (142, 'AZO', 'AutoZone', 'Consumer Discretionary'),
    (143, 'BALL', 'Ball Corporation', 'Materials'),
    (144, 'BAX', 'Baxter International', 'Health Care'),
    (145, 'BBY', 'Best Buy', 'Consumer Discretionary'),
    (146, 'BDX', 'Becton Dickinson', 'Health Care'),
    (147, 'BEN', 'Franklin Resources', 'Financials'),
    (148, 'BF-B', 'Brown–Forman', 'Consumer Staples'),
    (149, 'BG', 'Bunge Global', 'Consumer Staples'),
    (150, 'BIIB', 'Biogen', 'Health Care'),
    (151, 'BKR', 'Baker Hughes', 'Energy'),
    (152, 'BLDR', 'Builders FirstSource', 'Industrials'),
    (153, 'BLK', 'BlackRock', 'Financials'),
    (154, 'BNY', 'BNY Mellon', 'Financials'),
    (155, 'BR', 'Broadridge Financial Solutions', 'Industrials'),
    (156, 'BRK-B', 'Berkshire Hathaway', 'Financials'),
    (157, 'BRO', 'Brown & Brown', 'Financials'),
    (158, 'BSX', 'Boston Scientific', 'Health Care'),
    (159, 'BXP', 'BXP, Inc.', 'Real Estate'),
    (160, 'CAH', 'Cardinal Health', 'Health Care'),
    (161, 'CARR', 'Carrier Global', 'Industrials'),
    (162, 'CASY', "Casey's", 'Consumer Staples'),
    (163, 'CB', 'Chubb Limited', 'Financials'),
    (164, 'CBOE', 'Cboe Global Markets', 'Financials'),
    (165, 'CBRE', 'CBRE Group', 'Real Estate'),
    (166, 'CCI', 'Crown Castle', 'Real Estate'),
    (167, 'CCL', 'Carnival Corporation', 'Consumer Discretionary'),
    (168, 'CDNS', 'Cadence Design Systems', 'Information Technology'),
    (169, 'CDW', 'CDW Corporation', 'Information Technology'),
    (170, 'CF', 'CF Industries', 'Materials'),
    (171, 'CFG', 'Citizens Financial Group', 'Financials'),
    (172, 'CHD', 'Church & Dwight', 'Consumer Staples'),
    (173, 'CHRW', 'C.H. Robinson', 'Industrials'),
    (174, 'CHTR', 'Charter Communications', 'Communication Services'),
    (175, 'CIEN', 'Ciena', 'Information Technology'),
    (176, 'CINF', 'Cincinnati Financial', 'Financials'),
    (177, 'CL', 'Colgate-Palmolive', 'Consumer Staples'),
    (178, 'CLX', 'Clorox', 'Consumer Staples'),
    (179, 'CMG', 'Chipotle Mexican Grill', 'Consumer Discretionary'),
    (180, 'CMI', 'Cummins', 'Industrials'),
    (181, 'CMS', 'CMS Energy', 'Utilities'),
    (182, 'CNC', 'Centene Corporation', 'Health Care'),
    (183, 'CNP', 'CenterPoint Energy', 'Utilities'),
    (184, 'COF', 'Capital One', 'Financials'),
    (185, 'COHR', 'Coherent Corp.', 'Information Technology'),
    (186, 'COO', 'Cooper Companies (The)', 'Health Care'),
    (187, 'COP', 'ConocoPhillips', 'Energy'),
    (188, 'COR', 'Cencora', 'Health Care'),
    (189, 'CPAY', 'Corpay', 'Financials'),
    (190, 'CPRT', 'Copart', 'Industrials'),
    (191, 'CPT', 'Camden Property Trust', 'Real Estate'),
    (192, 'CRH', 'CRH plc', 'Materials'),
    (193, 'CRL', 'Charles River Laboratories', 'Health Care'),
    (194, 'CSGP', 'CoStar Group', 'Real Estate'),
    (195, 'CSX', 'CSX Corporation', 'Industrials'),
    (196, 'CTAS', 'Cintas', 'Industrials'),
    (197, 'CTSH', 'Cognizant', 'Information Technology'),
    (198, 'CTVA', 'Corteva', 'Materials'),
    (199, 'CVNA', 'Carvana', 'Consumer Discretionary'),
    (200, 'CVS', 'CVS Health', 'Health Care'),
    (201, 'D', 'Dominion Energy', 'Utilities'),
    (202, 'DAL', 'Delta Air Lines', 'Industrials'),
    (203, 'DASH', 'DoorDash', 'Consumer Discretionary'),
    (204, 'DD', 'DuPont', 'Materials'),
    (205, 'DECK', 'Deckers Brands', 'Consumer Discretionary'),
    (206, 'DELL', 'Dell Technologies', 'Information Technology'),
    (207, 'DG', 'Dollar General', 'Consumer Staples'),
    (208, 'DGX', 'Quest Diagnostics', 'Health Care'),
    (209, 'DHI', 'D. R. Horton', 'Consumer Discretionary'),
    (210, 'DLR', 'Digital Realty', 'Real Estate'),
    (211, 'DLTR', 'Dollar Tree', 'Consumer Staples'),
    (212, 'DOC', 'Healthpeak Properties', 'Real Estate'),
    (213, 'DOV', 'Dover Corporation', 'Industrials'),
    (214, 'DOW', 'Dow Inc.', 'Materials'),
    (215, 'DPZ', "Domino's", 'Consumer Discretionary'),
    (216, 'DRI', 'Darden Restaurants', 'Consumer Discretionary'),
    (217, 'DTE', 'DTE Energy', 'Utilities'),
    (218, 'DUK', 'Duke Energy', 'Utilities'),
    (219, 'DVA', 'DaVita', 'Health Care'),
    (220, 'DVN', 'Devon Energy', 'Energy'),
    (221, 'DXCM', 'Dexcom', 'Health Care'),
    (222, 'EA', 'Electronic Arts', 'Communication Services'),
    (223, 'EBAY', 'eBay Inc.', 'Consumer Discretionary'),
    (224, 'ECHO', 'EchoStar', 'Communication Services'),
    (225, 'ECL', 'Ecolab', 'Materials'),
    (226, 'ED', 'Consolidated Edison', 'Utilities'),
    (227, 'EFX', 'Equifax', 'Industrials'),
    (228, 'EG', 'Everest Group', 'Financials'),
    (229, 'EIX', 'Edison International', 'Utilities'),
    (230, 'EL', 'Estée Lauder Companies (The)', 'Consumer Staples'),
    (231, 'ELV', 'Elevance Health', 'Health Care'),
    (232, 'EME', 'Emcor', 'Industrials'),
    (233, 'EMR', 'Emerson Electric', 'Industrials'),
    (234, 'EOG', 'EOG Resources', 'Energy'),
    (235, 'EQR', 'Equity Residential', 'Real Estate'),
    (236, 'EQT', 'EQT Corporation', 'Energy'),
    (237, 'ERIE', 'Erie Indemnity', 'Financials'),
    (238, 'ES', 'Eversource Energy', 'Utilities'),
    (239, 'ESS', 'Essex Property Trust', 'Real Estate'),
    (240, 'ETN', 'Eaton Corporation', 'Industrials'),
    (241, 'ETR', 'Entergy', 'Utilities'),
    (242, 'EVRG', 'Evergy', 'Utilities'),
    (243, 'EW', 'Edwards Lifesciences', 'Health Care'),
    (244, 'EXC', 'Exelon', 'Utilities'),
    (245, 'EXE', 'Expand Energy', 'Energy'),
    (246, 'EXPD', 'Expeditors International', 'Industrials'),
    (247, 'EXPE', 'Expedia Group', 'Consumer Discretionary'),
    (248, 'EXR', 'Extra Space Storage', 'Real Estate'),
    (249, 'FANG', 'Diamondback Energy', 'Energy'),
    (250, 'FAST', 'Fastenal', 'Industrials'),
    (251, 'FCX', 'Freeport-McMoRan', 'Materials'),
    (252, 'FDS', 'FactSet', 'Financials'),
    (253, 'FDX', 'FedEx', 'Industrials'),
    (254, 'FDXF', 'FedEx Freight', 'Industrials'),
    (255, 'FE', 'FirstEnergy', 'Utilities'),
    (256, 'FFIV', 'F5, Inc.', 'Information Technology'),
    (257, 'FICO', 'Fair Isaac', 'Information Technology'),
    (258, 'FIS', 'Fidelity National Information Services', 'Financials'),
    (259, 'FISV', 'Fiserv', 'Financials'),
    (260, 'FITB', 'Fifth Third Bancorp', 'Financials'),
    (261, 'FIX', 'Comfort Systems USA', 'Industrials'),
    (262, 'FLEX', 'Flex Ltd.', 'Information Technology'),
    (263, 'FOX', 'Fox Corporation (Class B)', 'Communication Services'),
    (264, 'FOXA', 'Fox Corporation (Class A)', 'Communication Services'),
    (265, 'FRT', 'Federal Realty Investment Trust', 'Real Estate'),
    (266, 'FSLR', 'First Solar', 'Information Technology'),
    (267, 'FTNT', 'Fortinet', 'Information Technology'),
    (268, 'FTV', 'Fortive', 'Industrials'),
    (269, 'GD', 'General Dynamics', 'Industrials'),
    (270, 'GDDY', 'GoDaddy', 'Information Technology'),
    (271, 'GEHC', 'GE HealthCare', 'Health Care'),
    (272, 'GEN', 'Gen Digital', 'Information Technology'),
    (273, 'GEV', 'GE Vernova', 'Industrials'),
    (274, 'GIS', 'General Mills', 'Consumer Staples'),
    (275, 'GL', 'Globe Life', 'Financials'),
    (276, 'GLW', 'Corning Inc.', 'Information Technology'),
    (277, 'GNRC', 'Generac', 'Industrials'),
    (278, 'GOOG', 'Alphabet Inc. (Class C)', 'Communication Services'),
    (279, 'GPC', 'Genuine Parts Company', 'Consumer Discretionary'),
    (280, 'GPN', 'Global Payments', 'Financials'),
    (281, 'GRMN', 'Garmin', 'Consumer Discretionary'),
    (282, 'GWW', 'W. W. Grainger', 'Industrials'),
    (283, 'HAL', 'Halliburton', 'Energy'),
    (284, 'HAS', 'Hasbro', 'Consumer Discretionary'),
    (285, 'HBAN', 'Huntington Bancshares', 'Financials'),
    (286, 'HCA', 'HCA Healthcare', 'Health Care'),
    (287, 'HD', 'Home Depot (The)', 'Consumer Discretionary'),
    (288, 'HIG', 'Hartford (The)', 'Financials'),
    (289, 'HII', 'Huntington Ingalls Industries', 'Industrials'),
    (290, 'HLT', 'Hilton Worldwide', 'Consumer Discretionary'),
    (291, 'HONA', 'Honeywell Aerospace', 'Industrials'),
    (292, 'HOOD', 'Robinhood Markets', 'Financials'),
    (293, 'HPE', 'Hewlett Packard Enterprise', 'Information Technology'),
    (294, 'HPQ', 'HP Inc.', 'Information Technology'),
    (295, 'HRL', 'Hormel Foods', 'Consumer Staples'),
    (296, 'HSIC', 'Henry Schein', 'Health Care'),
    (297, 'HST', 'Host Hotels & Resorts', 'Real Estate'),
    (298, 'HSY', 'Hershey Company (The)', 'Consumer Staples'),
    (299, 'HUBB', 'Hubbell Incorporated', 'Industrials'),
    (300, 'HUM', 'Humana', 'Health Care'),
    (301, 'HWM', 'Howmet Aerospace', 'Industrials'),
    (302, 'IBKR', 'Interactive Brokers', 'Financials'),
    (303, 'ICE', 'Intercontinental Exchange', 'Financials'),
    (304, 'IDXX', 'Idexx Laboratories', 'Health Care'),
    (305, 'IEX', 'IDEX Corporation', 'Industrials'),
    (306, 'IFF', 'International Flavors & Fragrances', 'Materials'),
    (307, 'INCY', 'Incyte', 'Health Care'),
    (308, 'INTU', 'Intuit', 'Information Technology'),
    (309, 'INVH', 'Invitation Homes', 'Real Estate'),
    (310, 'IP', 'International Paper', 'Materials'),
    (311, 'IQV', 'IQVIA', 'Health Care'),
    (312, 'IR', 'Ingersoll Rand', 'Industrials'),
    (313, 'IRM', 'Iron Mountain', 'Real Estate'),
    (314, 'IT', 'Gartner', 'Information Technology'),
    (315, 'ITW', 'Illinois Tool Works', 'Industrials'),
    (316, 'IVZ', 'Invesco', 'Financials'),
    (317, 'J', 'Jacobs Solutions', 'Industrials'),
    (318, 'JBHT', 'J.B. Hunt', 'Industrials'),
    (319, 'JBL', 'Jabil', 'Information Technology'),
    (320, 'JCI', 'Johnson Controls', 'Industrials'),
    (321, 'JKHY', 'Jack Henry & Associates', 'Financials'),
    (322, 'KDP', 'Keurig Dr Pepper', 'Consumer Staples'),
    (323, 'KEY', 'KeyCorp', 'Financials'),
    (324, 'KEYS', 'Keysight Technologies', 'Information Technology'),
    (325, 'KHC', 'Kraft Heinz', 'Consumer Staples'),
    (326, 'KIM', 'Kimco Realty', 'Real Estate'),
    (327, 'KKR', 'KKR & Co.', 'Financials'),
    (328, 'KLAC', 'KLA Corporation', 'Information Technology'),
    (329, 'KMB', 'Kimberly-Clark', 'Consumer Staples'),
    (330, 'KMI', 'Kinder Morgan', 'Energy'),
    (331, 'KR', 'Kroger', 'Consumer Staples'),
    (332, 'KVUE', 'Kenvue', 'Consumer Staples'),
    (333, 'L', 'Loews Corporation', 'Financials'),
    (334, 'LDOS', 'Leidos', 'Industrials'),
    (335, 'LEN', 'Lennar', 'Consumer Discretionary'),
    (336, 'LH', 'Labcorp', 'Health Care'),
    (337, 'LHX', 'L3Harris', 'Industrials'),
    (338, 'LII', 'Lennox International', 'Industrials'),
    (339, 'LIN', 'Linde plc', 'Materials'),
    (340, 'LITE', 'Lumentum', 'Information Technology'),
    (341, 'LMT', 'Lockheed Martin', 'Industrials'),
    (342, 'LNT', 'Alliant Energy', 'Utilities'),
    (343, 'LOW', "Lowe's", 'Consumer Discretionary'),
    (344, 'LULU', 'Lululemon Athletica', 'Consumer Discretionary'),
    (345, 'LUV', 'Southwest Airlines', 'Industrials'),
    (346, 'LVS', 'Las Vegas Sands', 'Consumer Discretionary'),
    (347, 'LYB', 'LyondellBasell', 'Materials'),
    (348, 'LYV', 'Live Nation Entertainment', 'Communication Services'),
    (349, 'MAA', 'Mid-America Apartment Communities', 'Real Estate'),
    (350, 'MAR', 'Marriott International', 'Consumer Discretionary'),
    (351, 'MAS', 'Masco', 'Industrials'),
    (352, 'MCD', "McDonald's", 'Consumer Discretionary'),
    (353, 'MCHP', 'Microchip Technology', 'Information Technology'),
    (354, 'MCK', 'McKesson Corporation', 'Health Care'),
    (355, 'MDT', 'Medtronic', 'Health Care'),
    (356, 'MET', 'MetLife', 'Financials'),
    (357, 'MGM', 'MGM Resorts', 'Consumer Discretionary'),
    (358, 'MKC', 'McCormick & Company', 'Consumer Staples'),
    (359, 'MLM', 'Martin Marietta Materials', 'Materials'),
    (360, 'MNST', 'Monster Beverage', 'Consumer Staples'),
    (361, 'MOS', 'Mosaic Company (The)', 'Materials'),
    (362, 'MPC', 'Marathon Petroleum', 'Energy'),
    (363, 'MRNA', 'Moderna', 'Health Care'),
    (364, 'MRSH', 'Marsh McLennan', 'Financials'),
    (365, 'MRVL', 'Marvell Technology', 'Information Technology'),
    (366, 'MSCI', 'MSCI Inc.', 'Financials'),
    (367, 'MSI', 'Motorola Solutions', 'Information Technology'),
    (368, 'MTB', 'M&T Bank', 'Financials'),
    (369, 'MTD', 'Mettler Toledo', 'Health Care'),
    (370, 'MU', 'Micron Technology', 'Information Technology'),
    (371, 'NCLH', 'Norwegian Cruise Line Holdings', 'Consumer Discretionary'),
    (372, 'NDAQ', 'Nasdaq, Inc.', 'Financials'),
    (373, 'NDSN', 'Nordson Corporation', 'Industrials'),
    (374, 'NEM', 'Newmont', 'Materials'),
    (375, 'NI', 'NiSource', 'Utilities'),
    (376, 'NKE', 'Nike, Inc.', 'Consumer Discretionary'),
    (377, 'NOC', 'Northrop Grumman', 'Industrials'),
    (378, 'NRG', 'NRG Energy', 'Utilities'),
    (379, 'NSC', 'Norfolk Southern', 'Industrials'),
    (380, 'NTAP', 'NetApp', 'Information Technology'),
    (381, 'NTRS', 'Northern Trust', 'Financials'),
    (382, 'NUE', 'Nucor', 'Materials'),
    (383, 'NVR', 'NVR, Inc.', 'Consumer Discretionary'),
    (384, 'NWS', 'News Corp (Class B)', 'Communication Services'),
    (385, 'NWSA', 'News Corp (Class A)', 'Communication Services'),
    (386, 'NXPI', 'NXP Semiconductors', 'Information Technology'),
    (387, 'O', 'Realty Income', 'Real Estate'),
    (388, 'ODFL', 'Old Dominion', 'Industrials'),
    (389, 'OKE', 'Oneok', 'Energy'),
    (390, 'OMC', 'Omnicom Group', 'Communication Services'),
    (391, 'ON', 'ON Semiconductor', 'Information Technology'),
    (392, 'ORLY', 'O’Reilly Automotive', 'Consumer Discretionary'),
    (393, 'OTIS', 'Otis Worldwide', 'Industrials'),
    (394, 'OXY', 'Occidental Petroleum', 'Energy'),
    (395, 'PAYX', 'Paychex', 'Industrials'),
    (396, 'PCAR', 'Paccar', 'Industrials'),
    (397, 'PCG', 'PG&E Corporation', 'Utilities'),
    (398, 'PEG', 'Public Service Enterprise Group', 'Utilities'),
    (399, 'PFG', 'Principal Financial Group', 'Financials'),
    (400, 'PG', 'Procter & Gamble', 'Consumer Staples'),
    (401, 'PGR', 'Progressive Corporation', 'Financials'),
    (402, 'PH', 'Parker Hannifin', 'Industrials'),
    (403, 'PHM', 'PulteGroup', 'Consumer Discretionary'),
    (404, 'PKG', 'Packaging Corporation of America', 'Materials'),
    (405, 'PM', 'Philip Morris International', 'Consumer Staples'),
    (406, 'PNC', 'PNC Financial Services', 'Financials'),
    (407, 'PNR', 'Pentair', 'Industrials'),
    (408, 'PNW', 'Pinnacle West Capital', 'Utilities'),
    (409, 'PODD', 'Insulet Corporation', 'Health Care'),
    (410, 'PPG', 'PPG Industries', 'Materials'),
    (411, 'PPL', 'PPL Corporation', 'Utilities'),
    (412, 'PRU', 'Prudential Financial', 'Financials'),
    (413, 'PSKY', 'Paramount Skydance Corporation', 'Communication Services'),
    (414, 'PSX', 'Phillips 66', 'Energy'),
    (415, 'PTC', 'PTC Inc.', 'Information Technology'),
    (416, 'PWR', 'Quanta Services', 'Industrials'),
    (417, 'Q', 'Qnity Electronics', 'Information Technology'),
    (418, 'QCOM', 'Qualcomm', 'Information Technology'),
    (419, 'RCL', 'Royal Caribbean Group', 'Consumer Discretionary'),
    (420, 'REG', 'Regency Centers', 'Real Estate'),
    (421, 'RF', 'Regions Financial Corporation', 'Financials'),
    (422, 'RJF', 'Raymond James Financial', 'Financials'),
    (423, 'RL', 'Ralph Lauren Corporation', 'Consumer Discretionary'),
    (424, 'RMD', 'ResMed', 'Health Care'),
    (425, 'ROK', 'Rockwell Automation', 'Industrials'),
    (426, 'ROL', 'Rollins, Inc.', 'Industrials'),
    (427, 'ROP', 'Roper Technologies', 'Information Technology'),
    (428, 'ROST', 'Ross Stores', 'Consumer Discretionary'),
    (429, 'RSG', 'Republic Services', 'Industrials'),
    (430, 'RVTY', 'Revvity', 'Health Care'),
    (431, 'SBAC', 'SBA Communications', 'Real Estate'),
    (432, 'SBUX', 'Starbucks', 'Consumer Discretionary'),
    (433, 'SHW', 'Sherwin-Williams', 'Materials'),
    (434, 'SJM', 'J.M. Smucker Company (The)', 'Consumer Staples'),
    (435, 'SLB', 'Schlumberger', 'Energy'),
    (436, 'SNA', 'Snap-on', 'Industrials'),
    (437, 'SNDK', 'Sandisk', 'Information Technology'),
    (438, 'SNPS', 'Synopsys', 'Information Technology'),
    (439, 'SO', 'Southern Company', 'Utilities'),
    (440, 'SOLV', 'Solventum', 'Health Care'),
    (441, 'SPG', 'Simon Property Group', 'Real Estate'),
    (442, 'SRE', 'Sempra', 'Utilities'),
    (443, 'STE', 'Steris', 'Health Care'),
    (444, 'STLD', 'Steel Dynamics', 'Materials'),
    (445, 'STT', 'State Street Corporation', 'Financials'),
    (446, 'STX', 'Seagate Technology', 'Information Technology'),
    (447, 'STZ', 'Constellation Brands', 'Consumer Staples'),
    (448, 'SW', 'Smurfit Westrock', 'Materials'),
    (449, 'SWK', 'Stanley Black & Decker', 'Industrials'),
    (450, 'SWKS', 'Skyworks Solutions', 'Information Technology'),
    (451, 'SYF', 'Synchrony Financial', 'Financials'),
    (452, 'SYY', 'Sysco', 'Consumer Staples'),
    (453, 'TAP', 'Molson Coors Beverage Company', 'Consumer Staples'),
    (454, 'TDG', 'TransDigm Group', 'Industrials'),
    (455, 'TDY', 'Teledyne Technologies', 'Information Technology'),
    (456, 'TECH', 'Bio-Techne', 'Health Care'),
    (457, 'TEL', 'TE Connectivity', 'Information Technology'),
    (458, 'TER', 'Teradyne', 'Information Technology'),
    (459, 'TFC', 'Truist Financial', 'Financials'),
    (460, 'TGT', 'Target Corporation', 'Consumer Staples'),
    (461, 'TJX', 'TJX Companies', 'Consumer Discretionary'),
    (462, 'TKO', 'TKO Group Holdings', 'Communication Services'),
    (463, 'TMUS', 'T-Mobile US', 'Communication Services'),
    (464, 'TPL', 'Texas Pacific Land Corporation', 'Energy'),
    (465, 'TPR', 'Tapestry, Inc.', 'Consumer Discretionary'),
    (466, 'TRGP', 'Targa Resources', 'Energy'),
    (467, 'TRMB', 'Trimble Inc.', 'Information Technology'),
    (468, 'TROW', 'T. Rowe Price', 'Financials'),
    (469, 'TRV', 'Travelers Companies (The)', 'Financials'),
    (470, 'TSCO', 'Tractor Supply', 'Consumer Discretionary'),
    (471, 'TSN', 'Tyson Foods', 'Consumer Staples'),
    (472, 'TT', 'Trane Technologies', 'Industrials'),
    (473, 'TTD', 'Trade Desk (The)', 'Communication Services'),
    (474, 'TTWO', 'Take-Two Interactive', 'Communication Services'),
    (475, 'TXT', 'Textron', 'Industrials'),
    (476, 'TYL', 'Tyler Technologies', 'Information Technology'),
    (477, 'UAL', 'United Airlines Holdings', 'Industrials'),
    (478, 'UDR', 'UDR, Inc.', 'Real Estate'),
    (479, 'UHS', 'Universal Health Services', 'Health Care'),
    (480, 'ULTA', 'Ulta Beauty', 'Consumer Discretionary'),
    (481, 'UPS', 'United Parcel Service', 'Industrials'),
    (482, 'URI', 'United Rentals', 'Industrials'),
    (483, 'USB', 'U.S. Bancorp', 'Financials'),
    (484, 'VEEV', 'Veeva Systems', 'Health Care'),
    (485, 'VICI', 'Vici Properties', 'Real Estate'),
    (486, 'VLO', 'Valero Energy', 'Energy'),
    (487, 'VLTO', 'Veralto', 'Industrials'),
    (488, 'VMC', 'Vulcan Materials Company', 'Materials'),
    (489, 'VRSK', 'Verisk Analytics', 'Industrials'),
    (490, 'VRSN', 'Verisign', 'Information Technology'),
    (491, 'VRT', 'Vertiv', 'Industrials'),
    (492, 'VST', 'Vistra Corp.', 'Utilities'),
    (493, 'VTR', 'Ventas', 'Real Estate'),
    (494, 'VTRS', 'Viatris', 'Health Care'),
    (495, 'WAB', 'Wabtec', 'Industrials'),
    (496, 'WAT', 'Waters Corporation', 'Health Care'),
    (497, 'WBD', 'Warner Bros. Discovery', 'Communication Services'),
    (498, 'WDAY', 'Workday, Inc.', 'Information Technology'),
    (499, 'WDC', 'Western Digital', 'Information Technology'),
    (500, 'WEC', 'WEC Energy Group', 'Utilities'),
    (501, 'WELL', 'Welltower', 'Real Estate'),
    (502, 'WM', 'Waste Management', 'Industrials'),
    (503, 'WMB', 'Williams Companies', 'Energy'),
    (504, 'WRB', 'W. R. Berkley Corporation', 'Financials'),
    (505, 'WSM', 'Williams-Sonoma, Inc.', 'Consumer Discretionary'),
    (506, 'WST', 'West Pharmaceutical Services', 'Health Care'),
    (507, 'WTW', 'Willis Towers Watson', 'Financials'),
    (508, 'WY', 'Weyerhaeuser', 'Real Estate'),
    (509, 'WYNN', 'Wynn Resorts', 'Consumer Discretionary'),
    (510, 'XEL', 'Xcel Energy', 'Utilities'),
    (511, 'XYL', 'Xylem Inc.', 'Industrials'),
    (512, 'YUM', 'Yum! Brands', 'Consumer Discretionary'),
    (513, 'ZBH', 'Zimmer Biomet', 'Health Care'),
    (514, 'ZBRA', 'Zebra Technologies', 'Information Technology'),
    (515, 'ZTS', 'Zoetis', 'Health Care'),
    (516, 'OGE', 'OGE Energy', 'Utilities'),
    (517, 'POR', 'Portland General Electric', 'Utilities'),
    (518, 'IDA', 'IDACORP', 'Utilities'),
    (519, 'MGEE', 'MGE Energy', 'Utilities'),
    (520, 'AVA', 'Avista Corp', 'Utilities'),
    (521, 'BKH', 'Black Hills Corp', 'Utilities'),
    (522, 'NWE', 'NorthWestern Energy', 'Utilities'),
    (523, 'OTTR', 'Otter Tail Corp', 'Utilities'),
    (524, 'TLN', 'Talen Energy', 'Utilities'),
    (525, 'AA', 'Alcoa', 'Materials'),
    (526, 'AAL', 'American Airlines Group', 'Industrials'),
    (527, 'AAON', 'AAON', 'Industrials'),
    (528, 'ACI', 'Albertsons', 'Consumer Staples'),
    (529, 'ACM', 'AECOM', 'Industrials'),
    (530, 'ADC', 'Agree Realty', 'Real Estate'),
    (531, 'AEIS', 'Advanced Energy', 'Information Technology'),
    (532, 'AFG', 'American Financial Group', 'Financials'),
    (533, 'AGCO', 'AGCO', 'Industrials'),
    (534, 'AHR', 'American Healthcare REIT', 'Real Estate'),
    (535, 'AIT', 'Applied Industrial Technologies', 'Industrials'),
    (536, 'ALGM', 'Allegro MicroSystems', 'Information Technology'),
    (537, 'ALK', 'Alaska Air Group', 'Industrials'),
    (538, 'ALLY', 'Ally Financial', 'Financials'),
    (539, 'ALSN', 'Allison Transmission', 'Industrials'),
    (540, 'ALV', 'Autoliv', 'Consumer Discretionary'),
    (541, 'AM', 'Antero Midstream', 'Energy'),
    (542, 'AMG', 'Affiliated Managers Group', 'Financials'),
    (543, 'AMH', 'American Homes 4 Rent', 'Real Estate'),
    (544, 'AMKR', 'Amkor Technology', 'Information Technology'),
    (545, 'AN', 'AutoNation', 'Consumer Discretionary'),
    (546, 'ANF', 'Abercrombie & Fitch', 'Consumer Discretionary'),
    (547, 'APG', 'APi Group', 'Industrials'),
    (548, 'APPF', 'AppFolio', 'Information Technology'),
    (549, 'AR', 'Antero Resources', 'Energy'),
    (550, 'ARMK', 'Aramark', 'Consumer Discretionary'),
    (551, 'ARW', 'Arrow Electronics', 'Information Technology'),
    (552, 'ARWR', 'Arrowhead Pharmaceuticals', 'Health Care'),
    (553, 'ASB', 'Associated Bank', 'Financials'),
    (554, 'ASH', 'Ashland Global', 'Materials'),
    (555, 'ATI', 'ATI Inc.', 'Industrials'),
    (556, 'ATR', 'AptarGroup', 'Materials'),
    (557, 'AVAV', 'AeroVironment', 'Industrials'),
    (558, 'AVNT', 'Avient', 'Materials'),
    (559, 'AVT', 'Avnet', 'Information Technology'),
    (560, 'AVTR', 'Avantor', 'Health Care'),
    (561, 'AXTA', 'Axalta', 'Materials'),
    (562, 'AYI', 'Acuity Brands', 'Industrials'),
    (563, 'BAH', 'Booz Allen Hamilton', 'Industrials'),
    (564, 'BBWI', 'Bath & Body Works, Inc.', 'Consumer Discretionary'),
    (565, 'BC', 'Brunswick', 'Consumer Discretionary'),
    (566, 'BCO', "Brink's", 'Industrials'),
    (567, 'BDC', 'Belden Inc.', 'Information Technology'),
    (568, 'BHF', 'Brighthouse Financial', 'Financials'),
    (569, 'BILL', 'Bill Holdings', 'Information Technology'),
    (570, 'BIO', 'Bio-Rad Laboratories', 'Health Care'),
    (571, 'BJ', "BJ's Wholesale Club", 'Consumer Staples'),
    (572, 'BMRN', 'BioMarin Pharmaceutical', 'Health Care'),
    (573, 'BRKR', 'Bruker', 'Health Care'),
    (574, 'BROS', 'Dutch Bros Inc.', 'Consumer Discretionary'),
    (575, 'BRX', 'Brixmor Property Group', 'Real Estate'),
    (576, 'BSY', 'Bentley Systems', 'Information Technology'),
    (577, 'BTSG', 'BrightSpring Health Services', 'Health Care'),
    (578, 'BURL', 'Burlington Stores', 'Consumer Discretionary'),
    (579, 'BWA', 'BorgWarner', 'Consumer Discretionary'),
    (580, 'BWXT', 'BWX Technologies', 'Industrials'),
    (581, 'BYD', 'Boyd Gaming', 'Consumer Discretionary'),
    (582, 'CACI', 'CACI International', 'Industrials'),
    (583, 'CAR', 'Avis Budget Group', 'Industrials'),
    (584, 'CART', 'Maplebear Inc.', 'Consumer Staples'),
    (585, 'CAVA', 'Cava Group', 'Consumer Discretionary'),
    (586, 'CBSH', 'Commerce Bancshares', 'Financials'),
    (587, 'CBT', 'Cabot Corp', 'Materials'),
    (588, 'CCK', 'Crown Holdings', 'Materials'),
    (589, 'CDE', 'Coeur Mining', 'Materials'),
    (590, 'CDP', 'COPT Defense Properties', 'Real Estate'),
    (591, 'CELH', 'Celsius Holdings', 'Consumer Staples'),
    (592, 'CFR', 'Frost Bank', 'Financials'),
    (593, 'CG', 'Carlyle Group (The)', 'Financials'),
    (594, 'CGNX', 'Cognex', 'Information Technology'),
    (595, 'CHDN', 'Churchill Downs Inc.', 'Consumer Discretionary'),
    (596, 'CHE', 'Chemed Corp.', 'Health Care'),
    (597, 'CHH', 'Choice Hotels', 'Consumer Discretionary'),
    (598, 'CHRD', 'Chord Energy', 'Energy'),
    (599, 'CHWY', 'Chewy', 'Consumer Discretionary'),
    (600, 'CLF', 'Cleveland-Cliffs', 'Materials'),
    (601, 'CLH', 'Clean Harbors', 'Industrials'),
    (602, 'CMC', 'Commercial Metals', 'Materials'),
    (603, 'CNH', 'CNH Industrial', 'Industrials'),
    (604, 'CNM', 'Core & Main', 'Industrials'),
    (605, 'CNO', 'CNO Financial Group', 'Financials'),
    (606, 'CNX', 'CNX Resources', 'Energy'),
    (607, 'COKE', 'Coca-Cola Consolidated', 'Consumer Staples'),
    (608, 'COLB', 'Columbia Banking System', 'Financials'),
    (609, 'COLM', 'Columbia Sportswear', 'Consumer Discretionary'),
    (610, 'CPRI', 'Capri Holdings', 'Consumer Discretionary'),
    (611, 'CR', 'Crane', 'Industrials'),
    (612, 'CRBG', 'Corebridge Financial', 'Financials'),
    (613, 'CROX', 'Crocs', 'Consumer Discretionary'),
    (614, 'CRS', 'Carpenter Technology', 'Industrials'),
    (615, 'CRUS', 'Cirrus Logic', 'Information Technology'),
    (616, 'CSL', 'Carlisle Companies', 'Industrials'),
    (617, 'CTRE', 'CareTrust REIT', 'Real Estate'),
    (618, 'CUBE', 'CubeSmart', 'Real Estate'),
    (619, 'CUZ', 'Cousins Properties', 'Real Estate'),
    (620, 'CVLT', 'CommVault Systems', 'Information Technology'),
    (621, 'CW', 'Curtiss-Wright', 'Industrials'),
    (622, 'CXT', 'Crane NXT', 'Information Technology'),
    (623, 'CYTK', 'Cytokinetics', 'Health Care'),
    (624, 'DAR', 'Darling Ingredients', 'Consumer Staples'),
    (625, 'DBX', 'Dropbox', 'Information Technology'),
    (626, 'DCI', 'Donaldson Company', 'Industrials'),
    (627, 'DINO', 'HF Sinclair', 'Energy'),
    (628, 'DKS', "Dick's Sporting Goods", 'Consumer Discretionary'),
    (629, 'DLB', 'Dolby', 'Information Technology'),
    (630, 'DOCN', 'DigitalOcean', 'Information Technology'),
    (631, 'DOCS', 'Doximity', 'Health Care'),
    (632, 'DOCU', 'Docusign', 'Information Technology'),
    (633, 'DT', 'Dynatrace', 'Information Technology'),
    (634, 'DTM', 'DT Midstream', 'Energy'),
    (635, 'DUOL', 'Duolingo', 'Consumer Discretionary'),
    (636, 'DY', 'Dycom Industries', 'Industrials'),
    (637, 'EEFT', 'Euronet Worldwide', 'Financials'),
    (638, 'EGP', 'EastGroup Properties', 'Real Estate'),
    (639, 'EHC', 'Encompass Health', 'Health Care'),
    (640, 'ELAN', 'Elanco', 'Health Care'),
    (641, 'ELF', 'e.l.f. Beauty', 'Consumer Staples'),
    (642, 'ELS', 'Equity Lifestyle Properties', 'Real Estate'),
    (643, 'ENS', 'EnerSys', 'Industrials'),
    (644, 'ENSG', 'Ensign Group', 'Health Care'),
    (645, 'ENTG', 'Entegris', 'Information Technology'),
    (646, 'EPR', 'EPR Properties', 'Real Estate'),
    (647, 'EQH', 'Equitable Holdings', 'Financials'),
    (648, 'ESAB', 'ESAB', 'Industrials'),
    (649, 'ESNT', 'Essent Group Ltd.', 'Financials'),
    (650, 'EVR', 'Evercore', 'Financials'),
    (651, 'EWBC', 'East West Bancorp', 'Financials'),
    (652, 'EXEL', 'Exelixis', 'Health Care'),
    (653, 'EXLS', 'EXL Service', 'Industrials'),
    (654, 'EXP', 'Eagle Materials', 'Materials'),
    (655, 'EXPO', 'Exponent, Inc.', 'Industrials'),
    (656, 'FAF', 'First American Financial Corporation', 'Financials'),
    (657, 'FBIN', 'Fortune Brands Innovations', 'Industrials'),
    (658, 'FCFS', 'FirstCash', 'Financials'),
    (659, 'FCN', 'FTI Consulting', 'Industrials'),
    (660, 'FFIN', 'First Financial Bankshares', 'Financials'),
    (661, 'FHI', 'Federated Hermes', 'Financials'),
    (662, 'FHN', 'First Horizon', 'Financials'),
    (663, 'FIVE', 'Five Below', 'Consumer Discretionary'),
    (664, 'FLG', 'Flagstar Bank', 'Financials'),
    (665, 'FLR', 'Fluor', 'Industrials'),
    (666, 'FLS', 'Flowserve', 'Industrials'),
    (667, 'FN', 'Fabrinet', 'Information Technology'),
    (668, 'FNB', 'FNB Corporation', 'Financials'),
    (669, 'FND', 'Floor & Decor', 'Consumer Discretionary'),
    (670, 'FNF', 'Fidelity National Financial', 'Financials'),
    (671, 'FOUR', 'Shift4', 'Financials'),
    (672, 'FR', 'First Industrial Realty Trust', 'Real Estate'),
    (673, 'FTI', 'TechnipFMC', 'Energy'),
    (674, 'G', 'Genpact', 'Industrials'),
    (675, 'GAP', 'Gap Inc.', 'Consumer Discretionary'),
    (676, 'GATX', 'GATX', 'Industrials'),
    (677, 'GBCI', 'Glacier Bancorp', 'Financials'),
    (678, 'GEF', 'Greif, Inc.', 'Materials'),
    (679, 'GGG', 'Graco Inc.', 'Industrials'),
    (680, 'GHC', 'Graham Holdings', 'Consumer Discretionary'),
    (681, 'GLPI', 'Gaming and Leisure Properties', 'Real Estate'),
    (682, 'GME', 'GameStop', 'Consumer Discretionary'),
    (683, 'GMED', 'Globus Medical', 'Health Care'),
    (684, 'GNTX', 'Gentex', 'Consumer Discretionary'),
    (685, 'GPK', 'Graphic Packaging', 'Materials'),
    (686, 'GWRE', 'Guidewire Software', 'Information Technology'),
    (687, 'GXO', 'GXO Logistics', 'Industrials'),
    (688, 'H', 'Hyatt', 'Consumer Discretionary'),
    (689, 'HAE', 'Haemonetics', 'Health Care'),
    (690, 'HALO', 'Halozyme', 'Health Care'),
    (691, 'HGV', 'Hilton Grand Vacations', 'Consumer Discretionary'),
    (692, 'HIMS', 'Hims & Hers Health', 'Health Care'),
    (693, 'HL', 'Hecla Mining', 'Materials'),
    (694, 'HLI', 'Houlihan Lokey', 'Financials'),
    (695, 'HLNE', 'Hamilton Lane', 'Financials'),
    (696, 'HOG', 'Harley-Davidson', 'Consumer Discretionary'),
    (697, 'HOMB', 'Home BancShares', 'Financials'),
    (698, 'HQY', 'HealthEquity', 'Health Care'),
    (699, 'HR', 'Healthcare Realty Trust', 'Real Estate'),
    (700, 'HRB', 'H&R Block', 'Consumer Discretionary'),
    (701, 'HWC', 'Hancock Whitney', 'Financials'),
    (702, 'HXL', 'Hexcel', 'Industrials'),
    (703, 'IBOC', 'Intl Bancshares Corp', 'Financials'),
    (704, 'IDCC', 'InterDigital', 'Information Technology'),
    (705, 'IESC', 'IES Holdings', 'Industrials'),
    (706, 'ILMN', 'Illumina, Inc.', 'Health Care'),
    (707, 'INGR', 'Ingredion', 'Consumer Staples'),
    (708, 'IPGP', 'IPG Photonics', 'Information Technology'),
    (709, 'IRT', 'Independence Realty Trust', 'Real Estate'),
    (710, 'ITT', 'ITT Inc.', 'Industrials'),
    (711, 'JAZZ', 'Jazz Pharmaceuticals', 'Health Care'),
    (712, 'JEF', 'Jefferies', 'Financials'),
    (713, 'JLL', 'Jones Lang LaSalle', 'Real Estate'),
    (714, 'KBH', 'KB Home', 'Consumer Discretionary'),
    (715, 'KBR', 'KBR, Inc.', 'Industrials'),
    (716, 'KD', 'Kyndryl', 'Information Technology'),
    (717, 'KEX', 'Kirby Corporation', 'Industrials'),
    (718, 'KNF', 'Knife River Corporation', 'Materials'),
    (719, 'KNSL', 'Kinsale Capital Group', 'Financials'),
    (720, 'KNX', 'Knight-Swift', 'Industrials'),
    (721, 'KRC', 'Kilroy Realty Corp', 'Real Estate'),
    (722, 'KRG', 'Kite Realty Group Trust', 'Real Estate'),
    (723, 'KRYS', 'Krystal Biotech', 'Health Care'),
    (724, 'KTOS', 'Kratos Defense & Security Solutions', 'Industrials'),
    (725, 'LAD', 'Lithia Motors', 'Consumer Discretionary'),
    (726, 'LAMR', 'Lamar Advertising Company', 'Real Estate'),
    (727, 'LEA', 'Lear', 'Consumer Discretionary'),
    (728, 'LECO', 'Lincoln Electric', 'Industrials'),
    (729, 'LFUS', 'Littelfuse', 'Information Technology'),
    (730, 'LIVN', 'LivaNova', 'Health Care'),
    (731, 'LNTH', 'Lantheus Holdings', 'Health Care'),
    (732, 'LOPE', 'Grand Canyon Education', 'Consumer Discretionary'),
    (733, 'LPX', 'Louisiana-Pacific', 'Industrials'),
    (734, 'LSCC', 'Lattice Semiconductor', 'Information Technology'),
    (735, 'LSTR', 'Landstar System', 'Industrials'),
    (736, 'M', "Macy's", 'Consumer Discretionary'),
    (737, 'MANH', 'Manhattan Associates', 'Information Technology'),
    (738, 'MAT', 'Mattel', 'Consumer Discretionary'),
    (739, 'MEDP', 'Medpace', 'Health Care'),
    (740, 'MIDD', 'Middleby', 'Industrials'),
    (741, 'MKSI', 'MKS Instruments', 'Information Technology'),
    (742, 'MLI', 'Mueller Industries', 'Industrials'),
    (743, 'MMS', 'Maximus Inc.', 'Industrials'),
    (744, 'MOG-A', 'Moog Inc.', 'Industrials'),
    (745, 'MOH', 'Molina Healthcare', 'Health Care'),
    (746, 'MORN', 'Morningstar, Inc.', 'Financials'),
    (747, 'MP', 'MP Materials', 'Materials'),
    (748, 'MSA', 'MSA Safety', 'Industrials'),
    (749, 'MSM', 'MSC Industrial Direct', 'Industrials'),
    (750, 'MTDR', 'Matador Resources', 'Energy'),
    (751, 'MTG', 'MGIC Investment Corporation', 'Financials'),
    (752, 'MTN', 'Vail Resorts', 'Consumer Discretionary'),
    (753, 'MTSI', 'MACOM Technology Solutions', 'Information Technology'),
    (754, 'MTZ', 'MasTec', 'Industrials'),
    (755, 'MUR', 'Murphy Oil', 'Energy'),
    (756, 'MUSA', 'Murphy USA', 'Consumer Discretionary'),
    (757, 'MZTI', 'The Marzetti Company', 'Consumer Staples'),
    (758, 'NBIX', 'Neurocrine Biosciences', 'Health Care'),
    (759, 'NEU', 'NewMarket Corporation', 'Materials'),
    (760, 'NFG', 'National Fuel Gas', 'Utilities'),
    (761, 'NJR', 'New Jersey Resources', 'Utilities'),
    (762, 'NLY', 'Annaly Capital Management', 'Financials'),
    (763, 'NNN', 'NNN Reit', 'Real Estate'),
    (764, 'NOV', 'NOV Inc.', 'Energy'),
    (765, 'NOVT', 'Novanta', 'Information Technology'),
    (766, 'NTNX', 'Nutanix', 'Information Technology'),
    (767, 'NVST', 'Envista Holdings', 'Health Care'),
    (768, 'NVT', 'nVent Electric plc', 'Industrials'),
    (769, 'NXST', 'Nexstar Media Group', 'Communication Services'),
    (770, 'NXT', 'Nextpower', 'Industrials'),
    (771, 'NYT', 'New York Times Company', 'Communication Services'),
    (772, 'OC', 'Owens Corning', 'Industrials'),
    (773, 'OGS', 'One Gas', 'Utilities'),
    (774, 'OHI', 'Omega Healthcare Investors', 'Real Estate'),
    (775, 'OLED', 'Universal Display', 'Information Technology'),
    (776, 'OLLI', "Ollie's Bargain Outlet", 'Consumer Discretionary'),
    (777, 'OLN', 'Olin Corporation', 'Materials'),
    (778, 'ONB', 'Old National Bank', 'Financials'),
    (779, 'ONTO', 'Onto Innovation', 'Information Technology'),
    (780, 'OPCH', 'Option Care Health', 'Health Care'),
    (781, 'ORA', 'Ormat Technologies', 'Utilities'),
    (782, 'ORI', 'Old Republic International', 'Financials'),
    (783, 'OSK', 'Oshkosh', 'Industrials'),
    (784, 'OVV', 'Ovintiv', 'Energy'),
    (785, 'OZK', 'Bank OZK', 'Financials'),
    (786, 'P', 'Everpure', 'Information Technology'),
    (787, 'PAG', 'Penske Automotive Group', 'Consumer Discretionary'),
    (788, 'PATH', 'UiPath', 'Information Technology'),
    (789, 'PB', 'Prosperity Bancshares', 'Financials'),
    (790, 'PBF', 'PBF Energy', 'Energy'),
    (791, 'PCTY', 'Paylocity', 'Industrials'),
    (792, 'PEGA', 'Pegasystems', 'Information Technology'),
    (793, 'PEN', 'Penumbra, Inc.', 'Health Care'),
    (794, 'PFGC', 'Performance Food Group', 'Consumer Staples'),
    (795, 'PII', 'Polaris', 'Consumer Discretionary'),
    (796, 'PINS', 'Pinterest', 'Communication Services'),
    (797, 'PK', 'Park Hotels & Resorts', 'Real Estate'),
    (798, 'PLNT', 'Planet Fitness', 'Consumer Discretionary'),
    (799, 'PNFP', 'Pinnacle Financial Partners', 'Financials'),
    (800, 'POST', 'Post Holdings', 'Consumer Staples'),
    (801, 'PPC', "Pilgrim's Pride", 'Consumer Staples'),
    (802, 'PR', 'Permian Resources', 'Energy'),
    (803, 'PRI', 'Primerica', 'Financials'),
    (804, 'PSN', 'Parsons Corporation', 'Industrials'),
    (805, 'PVH', 'PVH Corp.', 'Consumer Discretionary'),
    (806, 'QLYS', 'Qualys', 'Information Technology'),
    (807, 'R', 'Ryder', 'Industrials'),
    (808, 'RBA', 'RB Global', 'Industrials'),
    (809, 'RBC', 'RBC Bearings', 'Industrials'),
    (810, 'REXR', 'Rexford Industrial Realty', 'Real Estate'),
    (811, 'RGA', 'Reinsurance Group of America', 'Financials'),
    (812, 'RGEN', 'Repligen', 'Health Care'),
    (813, 'RGLD', 'Royal Gold', 'Materials'),
    (814, 'RH', 'RH', 'Consumer Discretionary'),
    (815, 'RLI', 'RLI Corp.', 'Financials'),
    (816, 'RMBS', 'Rambus', 'Information Technology'),
    (817, 'RNR', 'RenaissanceRe', 'Financials'),
    (818, 'ROIV', 'Roivant Sciences', 'Health Care'),
    (819, 'ROKU', 'Roku, Inc.', 'Communication Services'),
    (820, 'RPM', 'RPM International', 'Materials'),
    (821, 'RRC', 'Range Resources', 'Energy'),
    (822, 'RRX', 'Regal Rexnord', 'Industrials'),
    (823, 'RS', 'Reliance, Inc.', 'Materials'),
    (824, 'RYAN', 'Ryan Specialty', 'Financials'),
    (825, 'RYN', 'Rayonier', 'Real Estate'),
    (826, 'SAIA', 'Saia', 'Industrials'),
    (827, 'SAIC', 'Science Applications Intl Corp', 'Industrials'),
    (828, 'SAM', 'Boston Beer Company', 'Consumer Staples'),
    (829, 'SANM', 'Sanmina Corporation', 'Information Technology'),
    (830, 'SARO', 'StandardAero', 'Industrials'),
    (831, 'SBRA', 'Sabra Health Care REIT', 'Real Estate'),
    (832, 'SCI', 'Service Corp Intl', 'Consumer Discretionary'),
    (833, 'SEIC', 'SEI Investments Company', 'Financials'),
    (834, 'SF', 'Stifel', 'Financials'),
    (835, 'SFM', 'Sprouts Farmers Market', 'Consumer Staples'),
    (836, 'SGI', 'Somnigroup International', 'Consumer Discretionary'),
    (837, 'SHC', 'Sotera Health', 'Health Care'),
    (838, 'SIGI', 'Selective Insurance Group', 'Financials'),
    (839, 'SIRI', 'SiriusXM', 'Communication Services'),
    (840, 'SITM', 'SiTime', 'Information Technology'),
    (841, 'SLAB', 'Silicon Labs', 'Information Technology'),
    (842, 'SLGN', 'Silgan Holdings', 'Materials'),
    (843, 'SLM', 'SLM Corp', 'Financials'),
    (844, 'SMG', 'Scotts Miracle-Gro Company', 'Materials'),
    (845, 'SMTC', 'Semtech', 'Information Technology'),
    (846, 'SN', 'SharkNinja', 'Consumer Discretionary'),
    (847, 'SNX', 'TD Synnex', 'Information Technology'),
    (848, 'SOLS', 'Solstice Advanced Materials', 'Materials'),
    (849, 'SON', 'Sonoco', 'Materials'),
    (850, 'SPXC', 'SPX Technologies', 'Industrials'),
    (851, 'SR', 'Spire', 'Utilities'),
    (852, 'SSB', 'South State Bank', 'Financials'),
    (853, 'SSD', 'Simpson Manufacturing', 'Industrials'),
    (854, 'ST', 'Sensata Technologies', 'Industrials'),
    (855, 'STAG', 'STAG Industrial', 'Real Estate'),
    (856, 'STRL', 'Sterling Infrastructure', 'Industrials'),
    (857, 'STWD', 'Starwood Property Trust', 'Financials'),
    (858, 'SWX', 'Southwest Gas Corp', 'Utilities'),
    (859, 'SYNA', 'Synaptics', 'Information Technology'),
    (860, 'TCBI', 'Texas Capital Bancshares', 'Financials'),
    (861, 'TEX', 'Terex', 'Industrials'),
    (862, 'THC', 'Tenet Health', 'Health Care'),
    (863, 'THG', 'Hanover Insurance', 'Financials'),
    (864, 'THO', 'Thor Industries', 'Consumer Discretionary'),
    (865, 'TKR', 'Timken', 'Industrials'),
    (866, 'TNL', 'Travel + Leisure Co.', 'Consumer Discretionary'),
    (867, 'TOL', 'Toll Brothers', 'Consumer Discretionary'),
    (868, 'TOST', 'Toast, Inc.', 'Financials'),
    (869, 'TREX', 'Trex', 'Industrials'),
    (870, 'TRU', 'TransUnion', 'Industrials'),
    (871, 'TTC', 'Toro', 'Industrials'),
    (872, 'TTEK', 'Tetra Tech', 'Industrials'),
    (873, 'TTMI', 'TTM Technologies', 'Information Technology'),
    (874, 'TWLO', 'Twilio', 'Information Technology'),
    (875, 'TXNM', 'TXNM Energy', 'Utilities'),
    (876, 'TXRH', 'Texas Roadhouse', 'Consumer Discretionary'),
    (877, 'UBSI', 'United Bankshares', 'Financials'),
    (878, 'UFPI', 'UFP Industries', 'Industrials'),
    (879, 'UGI', 'UGI Corp', 'Utilities'),
    (880, 'ULS', 'UL Solutions', 'Industrials'),
    (881, 'UMBF', 'UMB Financial Corp.', 'Financials'),
    (882, 'UNM', 'Unum', 'Financials'),
    (883, 'USFD', 'US Foods', 'Consumer Staples'),
    (884, 'UTHR', 'United Therapeutics', 'Health Care'),
    (885, 'VAL', 'Valaris', 'Energy'),
    (886, 'VC', 'Visteon', 'Consumer Discretionary'),
    (887, 'VFC', 'VF Corporation', 'Consumer Discretionary'),
    (888, 'VIAV', 'Viavi Solutions', 'Information Technology'),
    (889, 'VICR', 'Vicor Corporation', 'Industrials'),
    (890, 'VLY', 'Valley Bank', 'Financials'),
    (891, 'VMI', 'Valmont Industries', 'Industrials'),
    (892, 'VNO', 'Vornado Realty Trust', 'Real Estate'),
    (893, 'VNOM', 'Viper Energy', 'Energy'),
    (894, 'VNT', 'Vontier', 'Information Technology'),
    (895, 'VOYA', 'Voya Financial', 'Financials'),
    (896, 'VVV', 'Valvoline', 'Consumer Discretionary'),
    (897, 'WAL', 'Western Alliance Bancorporation', 'Financials'),
    (898, 'WBS', 'Webster Bank', 'Financials'),
    (899, 'WCC', 'WESCO International', 'Industrials'),
    (900, 'WEX', 'WEX Inc.', 'Financials'),
    (901, 'WFRD', 'Weatherford International', 'Energy'),
    (902, 'WH', 'Wyndham Hotels & Resorts', 'Consumer Discretionary'),
    (903, 'WHR', 'Whirlpool Corporation', 'Consumer Discretionary'),
    (904, 'WING', 'Wingstop', 'Consumer Discretionary'),
    (905, 'WLK', 'Westlake Corporation', 'Materials'),
    (906, 'WMG', 'Warner Music Group', 'Communication Services'),
    (907, 'WMS', 'Advanced Drainage Systems', 'Industrials'),
    (908, 'WPC', 'W. P. Carey', 'Real Estate'),
    (909, 'WSO', 'Watsco', 'Industrials'),
    (910, 'WTFC', 'Wintrust Financial', 'Financials'),
    (911, 'WTRG', 'Essential Utilities', 'Utilities'),
    (912, 'WTS', 'Watts Water Technologies', 'Industrials'),
    (913, 'WWD', 'Woodward, Inc.', 'Industrials'),
    (914, 'XPO', 'XPO, Inc.', 'Industrials'),
    (915, 'XRAY', 'Dentsply Sirona', 'Health Care'),
    (916, 'YETI', 'Yeti Holdings', 'Consumer Discretionary'),
    (917, 'ZION', 'Zions Bancorporation', 'Financials'),
    (918, 'AAMI', 'Acadian Asset Management Inc.', 'Financials'),
    (919, 'AAP', 'Advance Auto Parts, Inc.', 'Consumer Discretionary'),
    (920, 'AAT', 'American Assets Trust', 'Real Estate'),
    (921, 'ABCB', 'Ameris Bancorp', 'Financials'),
    (922, 'ABG', 'Asbury Automotive Group', 'Consumer Discretionary'),
    (923, 'ABM', 'ABM Industries, Inc.', 'Industrials'),
    (924, 'ABR', 'Arbor Realty Trust', 'Financials'),
    (925, 'ACA', 'Arcosa, Inc.', 'Industrials'),
    (926, 'ACAD', 'Acadia Pharmaceuticals', 'Health Care'),
    (927, 'ACHC', 'Acadia Healthcare', 'Health Care'),
    (928, 'ACIW', 'ACI Worldwide', 'Information Technology'),
    (929, 'ACLS', 'Axcelis Technologies, Inc.', 'Information Technology'),
    (930, 'ACMR', 'ACM Research, Inc.', 'Information Technology'),
    (931, 'ACT', 'Enact Holdings, Inc.', 'Financials'),
    (932, 'ADAM', 'Adamas Trust, Inc.', 'Real Estate'),
    (933, 'ADEA', 'Adeia, Inc.', 'Information Technology'),
    (934, 'ADMA', 'ADMA Biologics, Inc.', 'Health Care'),
    (935, 'ADNT', 'Adient', 'Consumer Discretionary'),
    (936, 'ADT', 'ADT Inc.', 'Consumer Discretionary'),
    (937, 'ADUS', 'Addus HomeCare Corp.', 'Health Care'),
    (938, 'AEO', 'American Eagle Outfitters', 'Consumer Discretionary'),
    (939, 'AESI', 'Atlas Energy Solutions, Inc.', 'Energy'),
    (940, 'AGNT', 'eXp World Holdings, Inc.', 'Real Estate'),
    (941, 'AGO', 'Assured Guaranty Ltd.', 'Financials'),
    (942, 'AGX', 'Argan, Inc.', 'Industrials'),
    (943, 'AGYS', 'Agilysys, Inc.', 'Information Technology'),
    (944, 'AHCO', 'AdaptHealth Corp.', 'Health Care'),
    (945, 'AIN', 'Albany International Corp.', 'Industrials'),
    (946, 'AIR', 'AAR CORP.', 'Industrials'),
    (947, 'AKR', 'Acadia Realty Trust', 'Real Estate'),
    (948, 'ALG', 'Alamo Group', 'Industrials'),
    (949, 'ALGT', 'Allegiant Travel Company', 'Industrials'),
    (950, 'ALHC', 'Alignment Healthcare, Inc.', 'Health Care'),
    (951, 'ALKS', 'Alkermes plc', 'Health Care'),
    (952, 'ALRM', 'Alarm.Com, Inc.', 'Financials'),
    (953, 'AMN', 'Amn Healthcare Services, Inc.', 'Health Care'),
    (954, 'AMPH', 'Amphstar Pharmaceuticals, Inc.', 'Health Care'),
    (955, 'AMR', 'Alpha Metallurgical Resources, Inc.', 'Materials'),
    (956, 'AMRX', 'Amneal Pharmaceuticals', 'Health Care'),
    (957, 'AMSF', 'Amerisafe, Inc.', 'Financials'),
    (958, 'AMTM', 'Amentum', 'Industrials'),
    (959, 'ANDE', 'The Andersons, Inc.', 'Consumer Staples'),
    (960, 'ANIP', 'ANI Pharmaceuticals, Inc.', 'Health Care'),
    (961, 'AORT', 'Artivion', 'Health Care'),
    (962, 'AOSL', 'Alpha and Omega Semiconductor, Ltd.', 'Information Technology'),
    (963, 'APAM', 'Artisan Partners Asset Management, Inc.', 'Financials'),
    (964, 'APLE', 'Apple Hospitality REIT, Inc.', 'Real Estate'),
    (965, 'APOG', 'Apogee Enterprises, Inc.', 'Industrials'),
    (966, 'ARCB', 'ArcBest Corp.', 'Industrials'),
    (967, 'ARLO', 'Arlo Technologies', 'Information Technology'),
    (968, 'AROC', 'Archrock, Inc.', 'Energy'),
    (969, 'ARR', 'Armour Residential REIT', 'Real Estate'),
    (970, 'ASO', 'Academy Sports + Outdoors', 'Consumer Discretionary'),
    (971, 'ASTE', 'Astec Industries, Inc.', 'Industrials'),
    (972, 'ASTH', 'Astrana Health, Inc.', 'Health Care'),
    (973, 'ATEN', 'A10 Networks, Inc.', 'Information Technology'),
    (974, 'ATMU', 'Atmus Filtration Technologies Inc.', 'Industrials'),
    (975, 'AUB', 'Atlantic Union Bankshares, Corp.', 'Financials'),
    (976, 'AVNS', 'Avanos Medical, Inc.', 'Health Care'),
    (977, 'AWI', 'Armstrong World Industries, Inc.', 'Industrials'),
    (978, 'AWR', 'American States Water Company', 'Utilities'),
    (979, 'AX', 'Axos Financial, Inc.', 'Financials'),
    (980, 'AZTA', 'Azenta, Inc.', 'Health Care'),
    (981, 'AZZ', 'AZZ, Inc.', 'Industrials'),
    (982, 'BANC', 'Banc Of California, Inc.', 'Financials'),
    (983, 'BANF', 'Bancfirst Corp', 'Financials'),
    (984, 'BANR', 'Banner Corporation', 'Financials'),
    (985, 'BBT', 'Beacon Financial Corp.', 'Financials'),
    (986, 'BCC', 'Boise Cascade', 'Industrials'),
    (987, 'BCPC', 'Balchem Corporation', 'Materials'),
    (988, 'BFAM', 'Bright Horizons Family Solutions Inc.', 'Consumer Discretionary'),
    (989, 'BFH', 'Bread Financial Holdings, Inc.', 'Financials'),
    (990, 'BFS', 'Saul Centers, Inc.', 'Real Estate'),
    (991, 'BGC', 'BGC Group, Inc.', 'Financials'),
    (992, 'BHE', 'Benchmark Electronics, Inc.', 'Information Technology'),
    (993, 'BJRI', "BJ's Restaurants, Inc.", 'Consumer Discretionary'),
    (994, 'BKE', 'The Buckle, Inc.', 'Consumer Discretionary'),
    (995, 'BKU', 'BankUnited, Inc.', 'Financials'),
    (996, 'BL', 'BlackLine Systems, Inc.', 'Information Technology'),
    (997, 'BLFS', 'BioLife Solutions, Inc.', 'Health Care'),
    (998, 'BLKB', 'Blackbaud', 'Information Technology'),
    (999, 'BMI', 'Badger Meter, Inc.', 'Information Technology'),
    (1000, 'BNL', 'Broadstone Net Lease, Inc.', 'Real Estate'),
    (1001, 'BOH', 'Bank of Hawaii', 'Financials'),
    (1002, 'BOOT', 'Boot Barn Holdings, Inc.', 'Consumer Discretionary'),
    (1003, 'BOX', 'Box, Inc.', 'Information Technology'),
    (1004, 'BRC', 'Brady Corporation', 'Industrials'),
    (1005, 'BTU', 'Peabody Energy, Inc.', 'Energy'),
    (1006, 'BXMT', 'Blackstone Mortgage Trust, Inc.', 'Financials'),
    (1007, 'CACC', 'Credit Acceptance', 'Financials'),
    (1008, 'CAG', 'Conagra Brands', 'Consumer Staples'),
    (1009, 'CAKE', 'The Cheesecake Factory, Inc.', 'Consumer Discretionary'),
    (1010, 'CALM', 'Cal-Maine Foods, Inc.', 'Consumer Staples'),
    (1011, 'CALX', 'Calix', 'Information Technology'),
    (1012, 'CALY', 'Callaway Golf Company', 'Consumer Discretionary'),
    (1013, 'CARG', 'CarGurus', 'Communication Services'),
    (1014, 'CASH', 'Pathward Financial, Inc.', 'Financials'),
    (1015, 'CATY', 'Cathay General Bancorp', 'Financials'),
    (1016, 'CBRL', 'Cracker Barrel', 'Consumer Discretionary'),
    (1017, 'CBU', 'Community Bank System, Inc.', 'Financials'),
    (1018, 'CC', 'Chemours', 'Materials'),
    (1019, 'CCOI', 'Cogent Communications Holdings, Inc.', 'Communication Services'),
    (1020, 'CCS', 'Century Communities, Inc.', 'Consumer Discretionary'),
    (1021, 'CE', 'Celanese', 'Materials'),
    (1022, 'CENT', 'Central Garden & Pet Company', 'Consumer Staples'),
    (1023, 'CENTA', 'Central Garden & Pet Company (Class A)', 'Consumer Staples'),
    (1024, 'CENX', 'Century Aluminum Company', 'Materials'),
    (1025, 'CERT', 'Certara, Inc.', 'Health Care'),
    (1026, 'CFFN', 'Capitol Federal Savings Bank', 'Financials'),
    (1027, 'CHCO', 'City Holding Company', 'Financials'),
    (1028, 'CHEF', "Chefs' Warehouse, Inc.", 'Consumer Staples'),
    (1029, 'CLSK', 'CleanSpark, Inc.', 'Information Technology'),
    (1030, 'CNK', 'Cinemark Holdings, Inc.', 'Communication Services'),
    (1031, 'CNMD', 'CONMED Corporation', 'Health Care'),
    (1032, 'CNR', 'Core Natural Resources, Inc.', 'Energy'),
    (1033, 'CNS', 'Cohen & Steers, Inc.', 'Financials'),
    (1034, 'CNXC', 'Concentrix', 'Industrials'),
    (1035, 'CNXN', 'PC Connection, Inc.', 'Information Technology'),
    (1036, 'COCO', 'The Vita Coco Company', 'Consumer Staples'),
    (1037, 'COHU', 'Cohu, Inc.', 'Information Technology'),
    (1038, 'COLL', 'Collegium Pharmaceutical, Inc.', 'Health Care'),
    (1039, 'CON', 'Concentra Group Holdings Parent, Inc.', 'Health Care'),
    (1040, 'CORT', 'Corcept Therapeutics Incorporated', 'Health Care'),
    (1041, 'COTY', 'Coty', 'Consumer Staples'),
    (1042, 'CPB', "The Campbell's Company", 'Consumer Staples'),
    (1043, 'CPF', 'Central Pacific Financial Corp.', 'Financials'),
    (1044, 'CPK', 'Chesapeake Utilities Corp.', 'Utilities'),
    (1045, 'CPRX', 'Catalyst Pharmaceuticals Partners, Inc.', 'Health Care'),
    (1046, 'CRC', 'California Resources Corporation', 'Energy'),
    (1047, 'CRGY', 'Crescent Energy Company', 'Energy'),
    (1048, 'CRI', "Carter's, Inc.", 'Consumer Discretionary'),
    (1049, 'CRK', 'Comstock Resources, Inc.', 'Energy'),
    (1050, 'CRSR', 'Corsair Gaming', 'Information Technology'),
    (1051, 'CRVL', 'CorVel Corporation', 'Health Care'),
    (1052, 'CSR', 'Centerspace Trust', 'Real Estate'),
    (1053, 'CSW', 'CSW Industrials, Inc.', 'Industrials'),
    (1054, 'CTS', 'CTS Corporation', 'Information Technology'),
    (1055, 'CUBI', 'Customers Bancorp, Inc.', 'Financials'),
    (1056, 'CURB', 'Curbline Properties Corp.', 'Real Estate'),
    (1057, 'CVBF', 'CVB Financial Corp.', 'Financials'),
    (1058, 'CVCO', 'Cavco Industries, Inc.', 'Consumer Discretionary'),
    (1059, 'CVI', 'CVR Energy, Inc.', 'Energy'),
    (1060, 'CVSA', 'Covista Inc.', 'Consumer Discretionary'),
    (1061, 'CWEN', 'Clearway Energy, Inc. (Class C)', 'Utilities'),
    (1062, 'CWK', 'Cushman & Wakefield plc', 'Real Estate'),
    (1063, 'CWST', 'Casella Waste Systems, Inc.', 'Industrials'),
    (1064, 'CWT', 'California Water Service Group', 'Utilities'),
    (1065, 'CXM', 'Sprinklr, Inc.', 'Information Technology'),
    (1066, 'CXW', 'CoreCivic', 'Industrials'),
    (1067, 'CZR', 'Caesars Entertainment', 'Consumer Discretionary'),
    (1068, 'DAN', 'Dana Incorporated', 'Consumer Discretionary'),
    (1069, 'DAVE', 'Dave, Inc.', 'Financials'),
    (1070, 'DBD', 'Diebold Nixdorf', 'Information Technology'),
    (1071, 'DCH', 'Dauch Corporation', 'Consumer Discretionary'),
    (1072, 'DCOM', 'Dime Community Bancshares, Inc.', 'Financials'),
    (1073, 'DEA', 'Easterly Government Properties, Inc.', 'Real Estate'),
    (1074, 'DEI', 'Douglas Emmett', 'Real Estate'),
    (1075, 'DFH', 'Dream Finders Homes, Inc.', 'Consumer Discretionary'),
    (1076, 'DFIN', 'Donnelley Financial Solutions, Inc.', 'Financials'),
    (1077, 'DGII', 'Digi International Inc.', 'Information Technology'),
    (1078, 'DIOD', 'Diodes Incorporated', 'Information Technology'),
    (1079, 'DLX', 'Deluxe Corporation', 'Industrials'),
    (1080, 'DMC', 'Del Monte Corporation', 'Consumer Staples'),
    (1081, 'DNOW', 'NOW Inc', 'Industrials'),
    (1082, 'DORM', 'Dorman Products, Inc.', 'Consumer Discretionary'),
    (1083, 'DRH', 'DiamondRock Hospitality Company', 'Real Estate'),
    (1084, 'DV', 'DoubleVerify Holdings Inc.', 'Communication Services'),
    (1085, 'DXC', 'DXC Technology', 'Information Technology'),
    (1086, 'DXPE', 'DXP Enterprises, Inc.', 'Industrials'),
    (1087, 'EAT', 'Brinker International, Inc.', 'Consumer Discretionary'),
    (1088, 'EBC', 'Eastern Bankshares, Inc.', 'Financials'),
    (1089, 'ECG', 'Everus Construction Group, Inc.', 'Industrials'),
    (1090, 'ECPG', 'Encore Capital Group, Inc.', 'Financials'),
    (1091, 'EFC', 'Ellington Financial, Inc.', 'Financials'),
    (1092, 'EFOR', 'Everforth Inc.', 'Information Technology'),
    (1093, 'EGBN', 'Eagle Bancorp Inc', 'Financials'),
    (1094, 'EIG', 'Employers Holdings, Inc.', 'Financials'),
    (1095, 'EMN', 'Eastman Chemical Company', 'Materials'),
    (1096, 'ENOV', 'Enovis', 'Health Care'),
    (1097, 'ENPH', 'Enphase Energy', 'Information Technology'),
    (1098, 'ENR', 'Energizer', 'Consumer Staples'),
    (1099, 'ENVA', 'Enova International, Inc.', 'Financials'),
    (1100, 'EPAC', 'Enerpac Tool Group', 'Industrials'),
    (1101, 'EPAM', 'EPAM Systems', 'Information Technology'),
    (1102, 'EPC', 'Edgewell Personal Care', 'Consumer Staples'),
    (1103, 'EPRT', 'Essential Properties Realty Trust, Inc.', 'Real Estate'),
    (1104, 'ESE', 'ESCO Technologies Inc.', 'Industrials'),
    (1105, 'ESI', 'Element Solutions', 'Materials'),
    (1106, 'ETSY', 'Etsy', 'Consumer Discretionary'),
    (1107, 'EVTC', 'EVERTEC, Inc.', 'Financials'),
    (1108, 'EXTR', 'Extreme Networks, Inc.', 'Information Technology'),
    (1109, 'EYE', 'National Vision Holdings', 'Consumer Discretionary'),
    (1110, 'EZPW', 'EZCORP, Inc.', 'Financials'),
    (1111, 'FA', 'First Advantage Corporation', 'Industrials'),
    (1112, 'FBK', 'FB Financial Corp.', 'Financials'),
    (1113, 'FBNC', 'First Bancorp (Southern Pines NC)', 'Financials'),
    (1114, 'FBP', 'First BanCorp (Puerto Rico)', 'Financials'),
    (1115, 'FBRT', 'Franklin BSP Realty Trust, Inc.', 'Real Estate'),
    (1116, 'FCF', 'First Commonwealth Financial, Corp.', 'Financials'),
    (1117, 'FCPT', 'Four Corners Property Trust, Inc.', 'Real Estate'),
    (1118, 'FELE', 'Franklin Electric', 'Industrials'),
    (1119, 'FFBC', 'First Financial Bancorp', 'Financials'),
    (1120, 'FG', 'F&G Annuities & Life, Inc.', 'Financials'),
    (1121, 'FHB', 'First Hawaiian, Inc.', 'Financials'),
    (1122, 'FIBK', 'First Interstate BancSystem, Inc.', 'Financials'),
    (1123, 'FIZZ', 'National Beverage Corp.', 'Consumer Staples'),
    (1124, 'FLO', 'Flowers Foods', 'Consumer Staples'),
    (1125, 'FMC', 'FMC Corporation', 'Materials'),
    (1126, 'FORM', 'FormFactor, Inc.', 'Information Technology'),
    (1127, 'FOXF', 'Fox Factory', 'Consumer Discretionary'),
    (1128, 'FRPT', 'Freshpet', 'Consumer Staples'),
    (1129, 'FSS', 'Federal Signal Corporation', 'Industrials'),
    (1130, 'FTDR', 'Frontdoor, Inc.', 'Consumer Discretionary'),
    (1131, 'FTRE', 'Fortrea', 'Health Care'),
    (1132, 'FUL', 'H.B. Fuller Company', 'Materials'),
    (1133, 'FULT', 'Fulton Financial Corporation', 'Financials'),
    (1134, 'FUN', 'Six Flags', 'Consumer Discretionary'),
    (1135, 'GBX', 'The Greenbrier Companies, Inc.', 'Industrials'),
    (1136, 'GEO', 'GEO Group, Inc.', 'Industrials'),
    (1137, 'GFF', 'Griffon Corporation', 'Industrials'),
    (1138, 'GIII', 'G-III Apparel Group, Ltd.', 'Consumer Discretionary'),
    (1139, 'GKOS', 'Glaukos Corp.', 'Health Care'),
    (1140, 'GNL', 'Global Net Lease, Inc.', 'Real Estate'),
    (1141, 'GNW', 'Genworth Financial, Inc.', 'Financials'),
    (1142, 'GO', 'Grocery Outlet', 'Consumer Staples'),
    (1143, 'GOLF', 'Acushnet Company', 'Consumer Discretionary'),
    (1144, 'GPI', 'Group 1 Automotive, Inc.', 'Consumer Discretionary'),
    (1145, 'GPOR', 'Gulfport Energy Corporation', 'Energy'),
    (1146, 'GRBK', 'Green Brick Partners, Inc.', 'Consumer Discretionary'),
    (1147, 'GSHD', 'Goosehead Insurance, Inc.', 'Financials'),
    (1148, 'GT', 'Goodyear Tire and Rubber Company', 'Consumer Discretionary'),
    (1149, 'GTES', 'Gates Corporation', 'Industrials'),
    (1150, 'GTM', 'ZoomInfo', 'Communication Services'),
    (1151, 'GTY', 'Getty Realty Corp.', 'Real Estate'),
    (1152, 'GVA', 'Granite Construction, Inc.', 'Industrials'),
    (1153, 'HAFC', 'Hanmi Financial Corporation', 'Financials'),
    (1154, 'HASI', 'Hannon Armstrong Sustainable Infrastructure Capital, Inc.', 'Financials'),
    (1155, 'HAYW', 'Hayward Holdings, Inc.', 'Industrials'),
    (1156, 'HCC', 'Warrior Met Coal, Inc.', 'Materials'),
    (1157, 'HCI', 'HCI Group, Inc.', 'Financials'),
    (1158, 'HCSG', 'Healthcare Services Group, Inc.', 'Industrials'),
    (1159, 'HE', 'Hawaiian Electric Industries, Inc.', 'Utilities'),
    (1160, 'HFWA', 'Heritage Financial Corporation', 'Health Care'),
    (1161, 'HIW', 'Highwoods Properties', 'Real Estate'),
    (1162, 'HLIT', 'Harmonic Inc.', 'Information Technology'),
    (1163, 'HLX', 'Helix Energy Solutions Group, Inc.', 'Energy'),
    (1164, 'HMN', 'Horace Mann Educators Corporation', 'Financials'),
    (1165, 'HNI', 'HNI Corporation', 'Industrials'),
    (1166, 'HOPE', 'Hope Bancorp, Inc.', 'Financials'),
    (1167, 'HP', 'Helmerich & Payne, Inc.', 'Energy'),
    (1168, 'HRMY', 'Harmony Biosciences Holdings, Inc.', 'Health Care'),
    (1169, 'HSTM', 'HealthStream, Inc.', 'Health Care'),
    (1170, 'HTH', 'Hilltop Holdings Inc.', 'Financials'),
    (1171, 'HTLD', 'Heartland Express, Inc.', 'Industrials'),
    (1172, 'HTO', 'H2O America', 'Utilities'),
    (1173, 'HTZ', 'Hertz', 'Industrials'),
    (1174, 'HUBG', 'Hub Group, Inc.', 'Industrials'),
    (1175, 'HWKN', 'Hawkins, Inc.', 'Materials'),
    (1176, 'HZO', 'MarineMax, Inc.', 'Consumer Discretionary'),
    (1177, 'IART', 'Integra Lifesciences Holdings', 'Health Care'),
    (1178, 'IBP', 'Installed Building Products, Inc.', 'Consumer Discretionary'),
    (1179, 'ICHR', 'Ichor Holdings, Ltd.', 'Information Technology'),
    (1180, 'ICUI', 'ICU Medical', 'Health Care'),
    (1181, 'IIPR', 'Innovative Industrial Properties, Inc.', 'Real Estate'),
    (1182, 'INDB', 'Independent Bank Corp.', 'Financials'),
    (1183, 'INDV', 'Indivior', 'Health Care'),
    (1184, 'INSP', 'Inspire Medical Systems, Inc.', 'Health Care'),
    (1185, 'INSW', 'International Seaways, Inc.', 'Energy'),
    (1186, 'INVA', 'Innoviva, Inc.', 'Health Care'),
    (1187, 'INVX', 'Innovex International, Inc.', 'Energy'),
    (1188, 'IOSP', 'Innospec, Inc.', 'Materials'),
    (1189, 'IPAR', 'Inter Parfums, Inc.', 'Consumer Staples'),
    (1190, 'IRDM', 'Iridium Communications', 'Communication Services'),
    (1191, 'ITGR', 'Integer Holdings Corporation', 'Health Care'),
    (1192, 'ITRI', 'Itron, Inc.', 'Information Technology'),
    (1193, 'IVT', 'InvenTrust Properties', 'Real Estate'),
    (1194, 'JBGS', 'JBG Smith', 'Real Estate'),
    (1195, 'JBLU', 'JetBlue', 'Industrials'),
    (1196, 'JBSS', 'John B. Sanfilippo & Son, Inc.', 'Consumer Staples'),
    (1197, 'JBTM', 'JBT Marel Corporation', 'Industrials'),
    (1198, 'JJSF', 'J&J Snack Foods Corp.', 'Consumer Staples'),
    (1199, 'JOE', 'St. Joe Company', 'Real Estate'),
    (1200, 'JXN', 'Jackson Financial, Inc.', 'Financials'),
    (1201, 'KAI', 'Kadant Inc.', 'Industrials'),
    (1202, 'KALU', 'Kaiser Aluminum Corporation', 'Materials'),
    (1203, 'OPLN', 'OPENLANE, Inc.', 'Industrials'),
    (1204, 'KFY', 'Korn/Ferry International', 'Industrials'),
    (1205, 'KGS', 'Kodiak Gas Services, Inc.', 'Energy'),
    (1206, 'KLIC', 'Kulicke and Soffa Industries, Inc.', 'Information Technology'),
    (1207, 'KMPR', 'Kemper Corporation', 'Financials'),
    (1208, 'KMT', 'Kennametal', 'Industrials'),
    (1209, 'KMX', 'CarMax, Inc.', 'Consumer Discretionary'),
    (1210, 'KN', 'Knowles Corporation', 'Information Technology'),
    (1211, 'KNTK', 'Kinetik Holdings, Inc.', 'Energy'),
    (1212, 'KOP', 'Koppers Holdings, Inc.', 'Materials'),
    (1213, 'KSS', "Kohl's Corp.", 'Consumer Discretionary'),
    (1214, 'KTB', 'Kontoor Brands', 'Consumer Discretionary'),
    (1215, 'KWR', 'Quaker Chemical Corporation', 'Materials'),
    (1216, 'LAUR', 'Laureate Education, Inc.', 'Consumer Discretionary'),
    (1217, 'LAZ', 'Lazard', 'Financials'),
    (1218, 'LBRT', 'Liberty Energy, Inc.', 'Energy'),
    (1219, 'LCII', 'LCI Industries', 'Consumer Discretionary'),
    (1220, 'LEG', 'Leggett & Platt', 'Consumer Discretionary'),
    (1221, 'LFST', 'Lifestance Health', 'Health Care'),
    (1222, 'LGIH', 'LGI Homes', 'Consumer Discretionary'),
    (1223, 'LIF', 'Life360', 'Information Technology'),
    (1224, 'LGND', 'Ligand Pharmaceuticals, Inc.', 'Health Care'),
    (1225, 'LKFN', 'Lakeland Financial', 'Financials'),
    (1226, 'LKQ', 'LKQ Corporation', 'Consumer Discretionary'),
    (1227, 'LMAT', 'LeMaitre Vascular', 'Health Care'),
    (1228, 'LNC', 'Lincoln Financial', 'Financials'),
    (1229, 'LNN', 'Lindsay Corporation', 'Materials'),
    (1230, 'LPG', 'Dorian LPG Ltd.', 'Energy'),
    (1231, 'LQDA', 'Liquidia Corporation', 'Health Care'),
    (1232, 'LQDT', 'Liquidity Services, Inc.', 'Industrials'),
    (1233, 'LRN', 'Stride, Inc.', 'Consumer Discretionary'),
    (1234, 'LTC', 'LTC Properties, Inc.', 'Real Estate'),
    (1235, 'LTH', 'Life Time Group Holdings, Inc.', 'Consumer Discretionary'),
    (1236, 'LUMN', 'Lumen Technologies', 'Communication Services'),
    (1237, 'LW', 'Lamb Weston', 'Consumer Staples'),
    (1238, 'LXP', 'Lexington Realty Trust', 'Real Estate'),
    (1239, 'LYFT', 'Lyft, Inc.', 'Industrials'),
    (1240, 'LZ', 'LegalZoom.com, Inc.', 'Industrials'),
    (1241, 'LZB', 'La-Z-Boy, Inc.', 'Consumer Discretionary'),
    (1242, 'MAC', 'Macerich', 'Real Estate'),
    (1243, 'MAN', 'ManpowerGroup', 'Industrials'),
    (1244, 'MARA', 'MARA Holdings, Inc.', 'Information Technology'),
    (1245, 'MATW', 'Matthews International Corporation', 'Consumer Discretionary'),
    (1246, 'MATX', 'Matson, Inc.', 'Industrials'),
    (1247, 'MBC', 'MasterBrand, Inc.', 'Industrials'),
    (1248, 'MBGL', 'Mobility Global, Inc.', 'Industrials'),
    (1249, 'MBIN', 'Merchants Bancorp', 'Financials'),
    (1250, 'MC', 'Moelis & Company', 'Financials'),
    (1251, 'MCRI', 'Monarch Casino & Resort, Inc.', 'Consumer Discretionary'),
    (1252, 'MCY', 'Mercury General', 'Financials'),
    (1253, 'MD', 'Pediatrix Medical Group', 'Health Care'),
    (1254, 'MDU', 'MDU Resources Group, Inc.', 'Utilities'),
    (1255, 'MFP', 'Midera Food Processing, Inc.', 'Industrials'),
    (1256, 'MGY', 'Magnolia Oil & Gas, Corp.', 'Energy'),
    (1257, 'MHK', 'Mohawk Industries', 'Consumer Discretionary'),
    (1258, 'MHO', 'M/I Homes, Inc.', 'Consumer Discretionary'),
    (1259, 'MIR', 'Mirion Technologies, Inc.', 'Information Technology'),
    (1260, 'MKTX', 'MarketAxess', 'Financials'),
    (1261, 'MLKN', 'MillerKnoll, Inc.', 'Industrials'),
    (1262, 'MMI', 'Marcus & Millichap, Inc.', 'Real Estate'),
    (1263, 'MMSI', 'Merit Medical Systems, Inc.', 'Health Care'),
    (1264, 'MPT', 'Medical Properties Trust', 'Real Estate'),
    (1265, 'MRCY', 'Mercury Systems', 'Industrials'),
    (1266, 'MRP', 'Millrose Properties, Inc.', 'Real Estate'),
    (1267, 'MRTN', 'Marten Transport, Ltd.', 'Industrials'),
    (1268, 'MSEX', 'Middlesex Water Company', 'Utilities'),
    (1269, 'MSGS', 'Madison Square Garden Sports Corp.', 'Communication Services'),
    (1270, 'MTCH', 'Match Group', 'Communication Services'),
    (1271, 'MTH', 'Meritage Homes Corporation', 'Consumer Discretionary'),
    (1272, 'MTRN', 'Materion Corp.', 'Materials'),
    (1273, 'MTUS', 'Metallus Inc', 'Materials'),
    (1274, 'MTX', 'Minerals Technologies', 'Materials'),
    (1275, 'MWA', 'Mueller Water Products', 'Industrials'),
    (1276, 'MXL', 'MaxLinear, Inc.', 'Information Technology'),
    (1277, 'MYRG', 'MYR Group, Inc.', 'Industrials'),
    (1278, 'NABL', 'N-able, Inc.', 'Information Technology'),
    (1279, 'NATL', 'NCR Atleos', 'Financials'),
    (1280, 'NAVI', 'Navient', 'Financials'),
    (1281, 'NBHC', 'National Bank Holdings Corporation', 'Financials'),
    (1282, 'NBTB', 'NBT Bancorp, Inc.', 'Financials'),
    (1283, 'NE', 'Noble Corporation', 'Energy'),
    (1284, 'NEO', 'NeoGenomics Laboratories, Inc.', 'Health Care'),
    (1285, 'NEOG', 'Neogen', 'Health Care'),
    (1286, 'NGVT', 'Ingevity, Corp.', 'Materials'),
    (1287, 'NHC', 'National Healthcare, Corp.', 'Health Care'),
    (1288, 'NHI', 'National Health Investors, Inc.', 'Real Estate'),
    (1289, 'NIC', 'Nicolet Bankshares', 'Financials'),
    (1290, 'NMIH', 'NMI Holdings, Inc.', 'Financials'),
    (1291, 'NOG', 'Northern Oil and Gas, Inc.', 'Energy'),
    (1292, 'NPK', 'National Presto Industries, Inc.', 'Industrials'),
    (1293, 'NPO', 'EnPro Industries, Inc.', 'Industrials'),
    (1294, 'NSIT', 'Insight Enterprises, Inc.', 'Industrials'),
    (1295, 'NSP', 'Insperity', 'Industrials'),
    (1296, 'NSSC', 'Napco Security Technologies', 'Information Technology'),
    (1297, 'NTCT', 'NETSCOUT Systems, Inc.', 'Information Technology'),
    (1298, 'NTST', 'NETSTREIT Corp.', 'Real Estate'),
    (1299, 'NWBI', 'Northwest Bancshares, Inc.', 'Financials'),
    (1300, 'NWL', 'Newell Brands', 'Consumer Discretionary'),
    (1301, 'NWN', 'NW Natural', 'Utilities'),
    (1302, 'NX', 'Quanex Building Products Corporation', 'Industrials'),
    (1303, 'NXRT', 'NexPoint Residential Trust, Inc.', 'Real Estate'),
    (1304, 'OFG', 'OFG Bancorp', 'Financials'),
    (1305, 'OGN', 'Organon & Co.', 'Health Care'),
    (1306, 'OI', 'O-I Glass, Inc.', 'Materials'),
    (1307, 'OII', 'Oceaneering International, Inc.', 'Energy'),
    (1308, 'OMCL', 'Omnicell', 'Health Care'),
    (1309, 'OSIS', 'OSI Systems, Inc.', 'Information Technology'),
    (1310, 'OSW', 'OneSpaWorld Holdings Limited', 'Consumer Discretionary'),
    (1311, 'OUT', 'Outfront Media', 'Real Estate'),
    (1312, 'PAHC', 'Phibro Animal Health', 'Health Care'),
    (1313, 'PARR', 'Par Pacific Holdings, Inc.', 'Energy'),
    (1314, 'PAYC', 'Paycom', 'Industrials'),
    (1315, 'PAYO', 'Payoneer Global Inc.', 'Financials'),
    (1316, 'PATK', 'Patrick Industries, Inc.', 'Consumer Discretionary'),
    (1317, 'PBH', 'Prestige Consumer Healthcare', 'Health Care'),
    (1318, 'PBI', 'Pitney Bowes, Inc.', 'Industrials'),
    (1319, 'PCRX', 'Pacira BioSciences, Inc.', 'Health Care'),
    (1320, 'PDFS', 'PDF Solutions, Inc.', 'Information Technology'),
    (1321, 'PEB', 'Pebblebrook Hotel Trust', 'Real Estate'),
    (1322, 'PECO', 'Phillips Edison & Company', 'Real Estate'),
    (1323, 'PENG', 'Penguin Solutions, Inc.', 'Information Technology'),
    (1324, 'PENN', 'Penn Entertainment', 'Consumer Discretionary'),
    (1325, 'PFBC', 'Preferred Bank', 'Financials'),
    (1326, 'PFS', 'Provident Financial Services, Inc.', 'Financials'),
    (1327, 'PGNY', 'Progyny, Inc.', 'Health Care'),
    (1328, 'PHIN', 'PHINIA, Inc.', 'Consumer Discretionary'),
    (1329, 'PI', 'Impinj, Inc.', 'Information Technology'),
    (1330, 'PIPR', 'Piper Sandler Companies', 'Financials'),
    (1331, 'PJT', 'PJT Partners, Inc.', 'Financials'),
    (1332, 'PLAB', 'Photronics, Inc.', 'Information Technology'),
    (1333, 'PLMR', 'Palomar Holdings, Inc.', 'Financials'),
    (1334, 'PLUS', 'ePlus, Inc.', 'Information Technology'),
    (1335, 'PLXS', 'Plexus Corp.', 'Information Technology'),
    (1336, 'PMT', 'PennyMac Mortgage Investment Trust', 'Real Estate'),
    (1337, 'POOL', 'Pool Corporation', 'Consumer Discretionary'),
    (1338, 'POWI', 'Power Integrations', 'Information Technology'),
    (1339, 'POWL', 'Powell Industries, Inc.', 'Industrials'),
    (1340, 'PPLI', 'People Inc.', 'Communication Services'),
    (1341, 'PRDO', 'Perdoceo Education Corp.', 'Consumer Discretionary'),
    (1342, 'PRG', 'PROG Holdings, Inc.', 'Financials'),
    (1343, 'PRGO', 'Perrigo', 'Health Care'),
    (1344, 'PRGS', 'Progress Software Corporation', 'Information Technology'),
    (1345, 'PRIM', 'Primoris Services Corporation', 'Industrials'),
    (1346, 'PRK', 'Park National Corp.', 'Financials'),
    (1347, 'PRKS', 'United Parks & Resorts', 'Consumer Discretionary'),
    (1348, 'PRLB', 'Protolabs', 'Industrials'),
    (1349, 'PRSU', 'Pursuit Attractions & Hospitality, Inc.', 'Consumer Discretionary'),
    (1350, 'PRVA', 'Privia Health Group, Inc.', 'Health Care'),
    (1351, 'PSMT', 'PriceSmart', 'Consumer Staples'),
    (1352, 'PTCT', 'PTC Therapeutics, Inc.', 'Health Care'),
    (1353, 'PTEN', 'Patterson-UTI Energy, Inc.', 'Energy'),
    (1354, 'PTGX', 'Protagonist Therapeutics, Inc.', 'Health Care'),
    (1355, 'PTON', 'Peloton Interactive, Inc.', 'Consumer Discretionary'),
    (1356, 'PZZA', "Papa John's Pizza", 'Consumer Discretionary'),
    (1357, 'QDEL', 'QuidelOrtho', 'Health Care'),
    (1358, 'QNST', 'QuinStreet, Inc.', 'Communication Services'),
    (1359, 'QRVO', 'Qorvo', 'Information Technology'),
    (1360, 'QTWO', 'Q2 Holdings, Inc.', 'Information Technology'),
    (1361, 'RAMP', 'LiveRamp Holdings, Inc.', 'Information Technology'),
    (1362, 'RAL', 'Ralliant Corp', 'Information Technology'),
    (1363, 'RCUS', 'Arcus Biosciences, Inc.', 'Health Care'),
    (1364, 'RDN', 'Radian Group, Inc.', 'Financials'),
    (1365, 'RDNT', 'RadNet, Inc.', 'Health Care'),
    (1366, 'RELY', 'Remitly', 'Financials'),
    (1367, 'RES', 'RPC, Inc.', 'Energy'),
    (1368, 'REYN', 'Reynolds Consumer Products', 'Consumer Staples'),
    (1369, 'REX', 'REX American Resources Corporation', 'Energy'),
    (1370, 'REZI', 'Resideo Technologies, Inc.', 'Industrials'),
    (1371, 'RHI', 'Robert Half', 'Industrials'),
    (1372, 'RHP', 'Ryman Hospitality Properties', 'Real Estate'),
    (1373, 'RITM', 'Rithm Capital', 'Financials'),
    (1374, 'RNG', 'RingCentral, Inc.', 'Information Technology'),
    (1375, 'RNST', 'Renasant Corp.', 'Financials'),
    (1376, 'ROCK', 'Gibraltar Industries, Inc.', 'Industrials'),
    (1377, 'ROG', 'Rogers Corporation', 'Information Technology'),
    (1378, 'RRR', 'Red Rock Resorts, Inc.', 'Consumer Discretionary'),
    (1379, 'RSI', 'Rush Street Interactive, Inc.', 'Consumer Discretionary'),
    (1380, 'RUN', 'Sunrun', 'Industrials'),
    (1381, 'RUSHA', 'Rush Enterprises', 'Industrials'),
    (1382, 'RXO', 'RXO, Inc.', 'Industrials'),
    (1383, 'SAFE', 'Safehold, Inc.', 'Real Estate'),
    (1384, 'SABR', 'Sabre', 'Consumer Discretionary'),
    (1385, 'SAFT', 'Safety Insurance Group, Inc.', 'Financials'),
    (1386, 'SAH', 'Sonic Automotive, Inc.', 'Consumer Discretionary'),
    (1387, 'SBCF', 'Seacoast Banking Corporation of Florida', 'Financials'),
    (1388, 'SBH', 'Sally Beauty Holdings, Inc.', 'Consumer Discretionary'),
    (1389, 'SBSI', 'Southside Bancshares, Inc.', 'Financials'),
    (1390, 'SCHL', 'Scholastic Corporation', 'Consumer Discretionary'),
    (1391, 'SCL', 'Stepan Company', 'Materials'),
    (1392, 'SCSC', 'ScanSource, Inc.', 'Information Technology'),
    (1393, 'SDGR', 'Schrödinger, Inc.', 'Health Care'),
    (1394, 'SEDG', 'SolarEdge', 'Information Technology'),
    (1395, 'SEZL', 'Sezzle', 'Financials'),
    (1396, 'SFBS', 'ServisFirst Bancshares, Inc.', 'Financials'),
    (1397, 'SFNC', 'Simmons First National Corporation', 'Financials'),
    (1398, 'SHAK', 'Shake Shack, Inc.', 'Consumer Discretionary'),
    (1399, 'SHEN', 'Shenandoah Telecommunications Co', 'Communication Services'),
    (1400, 'SHO', 'Sunstone Hotel Investors, Inc.', 'Real Estate'),
    (1401, 'SHOO', 'Steven Madden, Ltd.', 'Consumer Discretionary'),
    (1402, 'SIG', 'Signet Jewelers', 'Consumer Discretionary'),
    (1403, 'SKT', 'Tanger Factory Outlet Centers, Inc.', 'Real Estate'),
    (1404, 'SKY', 'Champion Homes, Inc.', 'Consumer Discretionary'),
    (1405, 'SKYW', 'SkyWest, Inc.', 'Industrials'),
    (1406, 'SLG', 'SL Green Realty', 'Real Estate'),
    (1407, 'SLVM', 'Sylvamo Corp.', 'Materials'),
    (1408, 'SM', 'SM Energy Company', 'Energy'),
    (1409, 'SMP', 'Standard Motor Products, Inc.', 'Consumer Discretionary'),
    (1410, 'SMPL', 'Simply Good Foods Company', 'Consumer Staples'),
    (1411, 'SNDR', 'Schneider National', 'Industrials'),
    (1412, 'SNEX', 'StoneX Group Inc.', 'Financials'),
    (1413, 'SONO', 'Sonos, Inc.', 'Consumer Discretionary'),
    (1414, 'SPHR', 'Sphere Entertainment', 'Communication Services'),
    (1415, 'SPNT', 'SiriusPoint Ltd.', 'Financials'),
    (1416, 'SPSC', 'SPS Commerce, Inc.', 'Information Technology'),
    (1417, 'SRPT', 'Sarepta Therapeutics', 'Health Care'),
    (1418, 'STAA', 'STAAR Surgical Company', 'Health Care'),
    (1419, 'STBA', 'S&T Bancorp, Inc.', 'Financials'),
    (1420, 'STC', 'Stewart Information Services Corporation', 'Financials'),
    (1421, 'STEP', 'StepStone Group', 'Financials'),
    (1422, 'STRA', 'Strategic Education, Inc.', 'Consumer Discretionary'),
    (1423, 'SUPN', 'Supernus Pharmaceuticals, Inc.', 'Health Care'),
    (1424, 'SXI', 'Standex International Corporation', 'Industrials'),
    (1425, 'SXT', 'Sensient Technologies', 'Materials'),
    (1426, 'TALO', 'Talos Energy, Inc.', 'Energy'),
    (1427, 'TBBK', 'The Bancorp, Inc.', 'Financials'),
    (1428, 'TDC', 'Teradata', 'Information Technology'),
    (1429, 'TDS', 'Telephone and Data Systems, Inc.', 'Communication Services'),
    (1430, 'TDW', 'Tidewater, Inc.', 'Energy'),
    (1431, 'TFIN', 'Triumph Bancorp, Inc.', 'Financials'),
    (1432, 'TFX', 'Teleflex', 'Health Care'),
    (1433, 'TGTX', 'TG Therapeutics, Inc.', 'Health Care'),
    (1434, 'THRM', 'Gentherm Incorporated', 'Consumer Discretionary'),
    (1435, 'TILE', 'Interface, Inc.', 'Industrials'),
    (1436, 'TMDX', 'TransMedics Group, Inc.', 'Health Care'),
    (1437, 'TMP', 'Tompkins Financial Corporation', 'Financials'),
    (1438, 'TNC', 'Tennant Company', 'Industrials'),
    (1439, 'TNDM', 'Tandem Diabetes Care', 'Health Care'),
    (1440, 'TR', 'Tootsie Roll Industries, Inc.', 'Consumer Staples'),
    (1441, 'TRIP', 'TripAdvisor', 'Communication Services'),
    (1442, 'TRMK', 'Trustmark Corp.', 'Financials'),
    (1443, 'TRN', 'Trinity Industries, Inc.', 'Industrials'),
    (1444, 'TRNO', 'Terreno Realty Corporation', 'Real Estate'),
    (1445, 'TRST', 'TrustCo Bank Corp NY', 'Financials'),
    (1446, 'TRUP', 'Trupanion', 'Financials'),
    (1447, 'TWO', 'Two Harbors Investment Corp.', 'Financials'),
    (1448, 'UA', 'Under Armour (Class C)', 'Consumer Discretionary'),
    (1449, 'UAA', 'Under Armour (Class A)', 'Consumer Discretionary'),
    (1450, 'UCB', 'United Community Banks, Inc.', 'Financials'),
    (1451, 'UCTT', 'Ultra Clean Holdings, Inc.', 'Information Technology'),
    (1452, 'UE', 'Urban Edge Properties', 'Real Estate'),
    (1453, 'UFCS', 'United Fire Group, Inc.', 'Financials'),
    (1454, 'UFPT', 'UFP Technologies, Inc.', 'Health Care'),
    (1455, 'UNF', 'UniFirst Corporation', 'Industrials'),
    (1456, 'UNFI', 'United Natural Foods Inc', 'Consumer Staples'),
    (1457, 'UNIT', 'Uniti Group', 'Communication Services'),
    (1458, 'UPBD', 'Upbound Group, Inc.', 'Consumer Discretionary'),
    (1459, 'UPWK', 'Upwork, Inc.', 'Industrials'),
    (1460, 'URBN', 'Urban Outfitters, Inc.', 'Consumer Discretionary'),
    (1461, 'USLM', 'United States Lime & Minerals, Inc.', 'Materials'),
    (1462, 'USPH', 'U.S. Physical Therapy, Inc.', 'Health Care'),
    (1463, 'UTI', 'Universal Technical Institute', 'Consumer Discretionary'),
    (1464, 'UTL', 'Unitil Corporation', 'Utilities'),
    (1465, 'UVV', 'Universal Corporation', 'Consumer Staples'),
    (1466, 'VAC', 'Marriott Vacations Worldwide', 'Consumer Discretionary'),
    (1467, 'VCEL', 'Vericel', 'Health Care'),
    (1468, 'VCTR', 'Victory Capital Holdings, Inc.', 'Financials'),
    (1469, 'VCYT', 'Veracyte, Inc.', 'Health Care'),
    (1470, 'VECO', 'Veeco Instruments Inc.', 'Information Technology'),
    (1471, 'VGNT', 'Versigent PLC', 'Consumer Discretionary'),
    (1472, 'VIR', 'Vir Biotechnology, Inc.', 'Health Care'),
    (1473, 'VIRT', 'Virtu Financial, Inc.', 'Financials'),
    (1474, 'VRRM', 'Verra Mobility Corporation', 'Industrials'),
    (1475, 'VRTS', 'Virtus Investment Partners, Inc.', 'Financials'),
    (1476, 'VSAT', 'Viasat, Inc.', 'Information Technology'),
    (1477, 'VSEC', 'VSE Corporation', 'Industrials'),
    (1478, 'VSH', 'Vishay Intertechnology', 'Information Technology'),
    (1479, 'VSNT', 'Versant Media Group, Inc.', 'Communication Services'),
    (1480, 'VSTS', 'Vestis', 'Industrials'),
    (1481, 'VSXY', "Victoria's Secret", 'Consumer Discretionary'),
    (1482, 'VTOL', 'Bristow Group Inc.', 'Energy'),
    (1483, 'VYX', 'NCR Voyix', 'Information Technology'),
    (1484, 'WABC', 'Westamerica Bank', 'Financials'),
    (1485, 'WAFD', 'WaFd, Inc.', 'Financials'),
    (1486, 'WAY', 'Waystar Holding Corp', 'Health Care'),
    (1487, 'WD', 'Walker & Dunlop, Inc.', 'Financials'),
    (1488, 'WDFC', 'WD-40 Company', 'Consumer Staples'),
    (1489, 'WEN', "The Wendy's Company", 'Consumer Discretionary'),
    (1490, 'WERN', 'Werner Enterprises', 'Industrials'),
    (1491, 'WGO', 'Winnebago Industries, Inc.', 'Consumer Discretionary'),
    (1492, 'WHD', 'Cactus, Inc.', 'Energy'),
    (1493, 'WINA', 'Winmark', 'Consumer Discretionary'),
    (1494, 'WKC', 'World Kinect Corporation', 'Energy'),
    (1495, 'WLY', 'John Wiley & Sons', 'Communication Services'),
    (1496, 'WOR', 'Worthington Enterprises', 'Industrials'),
    (1497, 'WRBY', 'Warby Parker', 'Consumer Discretionary'),
    (1498, 'WRLD', 'World Acceptance Corporation', 'Financials'),
    (1499, 'WS', 'Worthington Steel', 'Materials'),
    (1500, 'WSBC', 'WesBanco', 'Financials'),
    (1501, 'WSC', 'WillScot Holdings Corp.', 'Industrials'),
    (1502, 'WSFS', 'WSFS Financial Corporation', 'Financials'),
    (1503, 'WSR', 'Whitestone REIT', 'Real Estate'),
    (1504, 'WT', 'WisdomTree Investments, Inc.', 'Financials'),
    (1505, 'WU', 'Western Union', 'Financials'),
    (1506, 'WWW', 'Wolverine World Wide, Inc.', 'Consumer Discretionary'),
    (1507, 'XHR', 'Xenia Hotels & Resorts, Inc.', 'Real Estate'),
    (1508, 'XNCR', 'Xencor Inc', 'Health Care'),
    (1509, 'XPEL', 'XPEL, Inc.', 'Consumer Discretionary'),
    (1510, 'YELP', 'Yelp, Inc.', 'Communication Services'),
    (1511, 'YOU', 'Clear Secure, Inc.', 'Information Technology'),
    (1512, 'ZD', 'Ziff Davis', 'Communication Services'),
    (1513, 'ZWS', 'Zurn Elkay Water Solutions Corp.', 'Industrials'),
    (1514, 'BIRK', 'Birkenstock Holding plc', 'Consumer Discretionary'),
    (1515, 'KVYO', 'Klaviyo Inc', 'Information Technology'),
    (1516, 'RDDT', 'Reddit Inc', 'Communication Services'),
    (1517, 'ALAB', 'Astera Labs Inc', 'Information Technology'),
    (1518, 'RBRK', 'Rubrik Inc', 'Information Technology'),
    (1519, 'LOAR', 'Loar Holdings Inc', 'Industrials'),
    (1520, 'SFD', 'Smithfield Foods Inc', 'Consumer Staples'),
    (1521, 'VG', 'Venture Global Inc', 'Energy'),
    (1522, 'IOT', 'Samsara Inc', 'Information Technology'),
    (1523, 'SPT', 'Sprout Social Inc', 'Information Technology'),
    (1524, 'AS', 'Amer Sports Inc', 'Consumer Discretionary'),
    (1525, 'MSTR', 'Strategy Inc', 'Information Technology'),
    (1526, 'CRWV', 'CoreWeave Inc', 'Information Technology'),
    (1527, 'SOFI', 'SoFi Technologies Inc', 'Financials'),
    (1528, 'AFRM', 'Affirm Holdings Inc', 'Financials'),
    (1529, 'UPST', 'Upstart Holdings Inc', 'Financials'),
    (1530, 'GTLB', 'GitLab Inc', 'Information Technology'),
    (1531, 'S', 'SentinelOne Inc', 'Information Technology'),
    (1532, 'MDB', 'MongoDB Inc', 'Information Technology'),
    (1533, 'TEAM', 'Atlassian Corp', 'Information Technology'),
    (1534, 'ESTC', 'Elastic N.V.', 'Information Technology'),
    (1535, 'FROG', 'JFrog Ltd', 'Information Technology'),
    (1536, 'PCOR', 'Procore Technologies Inc', 'Information Technology'),
    (1537, 'FRSH', 'Freshworks Inc', 'Information Technology'),
    (1538, 'ASAN', 'Asana Inc', 'Information Technology'),
    (1539, 'MNDY', 'monday.com Ltd', 'Information Technology'),
    (1540, 'WIX', 'Wix.com Ltd', 'Information Technology'),
    (1541, 'U', 'Unity Software Inc', 'Information Technology'),
    (1542, 'DKNG', 'DraftKings Inc', 'Consumer Discretionary'),
    (1543, 'W', 'Wayfair Inc', 'Consumer Discretionary'),
    (1544, 'SFIX', 'Stitch Fix Inc', 'Consumer Discretionary'),
    (1545, 'FIGS', 'FIGS Inc', 'Consumer Discretionary'),
    (1546, 'WOOF', 'Petco Health and Wellness Company Inc', 'Consumer Discretionary'),
    (1547, 'LEVI', 'Levi Strauss & Co', 'Consumer Discretionary'),
    (1548, 'PLAY', "Dave & Buster's Entertainment Inc", 'Consumer Discretionary'),
    (1549, 'YUMC', 'Yum China Holdings Inc', 'Consumer Discretionary'),
]

TICKERS = [row[1] for row in UNIVERSE]

# Every symbol below was smoke-tested against yfinance and returns a live quote (see the
# no-fabricated-data rule). Bad/delisted symbols are skipped by the /api/world router rather
# than shown blank, but we keep the lists clean so the World tab fills honestly.
WORLD_INDICES = [
    ('S&P 500', '^GSPC'), ('Dow Jones', '^DJI'), ('Nasdaq Comp', '^IXIC'),
    ('Nasdaq 100', '^NDX'), ('S&P 400 Mid', '^MID'), ('Russell 2000', '^RUT'),
    ('NYSE Comp', '^NYA'), ('VIX', '^VIX'), ('FTSE 100', '^FTSE'), ('DAX', '^GDAXI'),
    ('CAC 40', '^FCHI'), ('Euro Stoxx 50', '^STOXX50E'), ('STOXX 600', '^STOXX'),
    ('IBEX 35', '^IBEX'), ('SMI', '^SSMI'), ('AEX', '^AEX'), ('FTSE MIB', 'FTSEMIB.MI'),
    ('Nikkei 225', '^N225'), ('Hang Seng', '^HSI'), ('Shanghai Comp', '000001.SS'),
    ('ASX 200', '^AXJO'), ('KOSPI', '^KS11'), ('Taiwan Weighted', '^TWII'),
    ('Sensex', '^BSESN'), ('Nifty 50', '^NSEI'), ('Jakarta Comp', '^JKSE'),
    ('KLCI', '^KLSE'), ('Straits Times', '^STI'), ('NZX 50', '^NZ50'),
    ('TSX Comp', '^GSPTSE'), ('Bovespa', '^BVSP'), ('IPC Mexico', '^MXX'),
    ('TA-125', '^TA125.TA'), ('Tadawul', '^TASI.SR'),
]
WORLD_FX = [
    ('EUR/USD', 'EURUSD=X'), ('GBP/USD', 'GBPUSD=X'), ('USD/JPY', 'USDJPY=X'),
    ('USD/CHF', 'USDCHF=X'), ('AUD/USD', 'AUDUSD=X'), ('USD/CAD', 'USDCAD=X'),
    ('USD/CNH', 'USDCNH=X'), ('NZD/USD', 'NZDUSD=X'), ('EUR/GBP', 'EURGBP=X'),
    ('EUR/JPY', 'EURJPY=X'), ('GBP/JPY', 'GBPJPY=X'), ('EUR/CHF', 'EURCHF=X'),
    ('AUD/JPY', 'AUDJPY=X'), ('CAD/JPY', 'CADJPY=X'), ('CHF/JPY', 'CHFJPY=X'),
    ('NZD/JPY', 'NZDJPY=X'), ('EUR/AUD', 'EURAUD=X'), ('GBP/AUD', 'GBPAUD=X'),
    ('USD/HKD', 'USDHKD=X'), ('USD/SGD', 'USDSGD=X'), ('USD/INR', 'USDINR=X'),
    ('USD/MXN', 'USDMXN=X'), ('USD/BRL', 'USDBRL=X'), ('USD/ZAR', 'USDZAR=X'),
    ('USD/TRY', 'USDTRY=X'), ('USD/SEK', 'USDSEK=X'), ('USD/NOK', 'USDNOK=X'),
    ('USD/DKK', 'USDDKK=X'), ('USD/PLN', 'USDPLN=X'), ('USD/KRW', 'USDKRW=X'),
    ('USD/THB', 'USDTHB=X'), ('USD/TWD', 'USDTWD=X'), ('USD/CNY', 'USDCNY=X'),
    ('AUD/CAD', 'AUDCAD=X'), ('AUD/NZD', 'AUDNZD=X'), ('CAD/CHF', 'CADCHF=X'),
    ('EUR/NZD', 'EURNZD=X'), ('GBP/NZD', 'GBPNZD=X'), ('EUR/DKK', 'EURDKK=X'),
    ('EUR/SEK', 'EURSEK=X'), ('EUR/NOK', 'EURNOK=X'), ('USD/CZK', 'USDCZK=X'),
    ('USD/HUF', 'USDHUF=X'),
    ('Dollar Index', 'DX-Y.NYB'),
]
WORLD_COMMODITIES = [
    ('WTI Crude', 'CL=F'), ('Brent Crude', 'BZ=F'), ('RBOB Gasoline', 'RB=F'),
    ('Heating Oil', 'HO=F'), ('Nat Gas', 'NG=F'), ('Gold', 'GC=F'), ('Silver', 'SI=F'),
    ('Platinum', 'PL=F'), ('Palladium', 'PA=F'), ('Copper', 'HG=F'), ('Corn', 'ZC=F'),
    ('Wheat', 'ZW=F'), ('Soybeans', 'ZS=F'), ('Soybean Oil', 'ZL=F'),
    ('Soybean Meal', 'ZM=F'), ('Oats', 'ZO=F'), ('Rough Rice', 'ZR=F'), ('Coffee', 'KC=F'),
    ('Cocoa', 'CC=F'), ('Sugar', 'SB=F'), ('Cotton', 'CT=F'), ('Orange Juice', 'OJ=F'),
    ('Live Cattle', 'LE=F'), ('Feeder Cattle', 'GF=F'), ('Lean Hogs', 'HE=F'),
    ('Lumber', 'LBR=F'), ('Aluminum', 'ALI=F'), ('Class III Milk', 'DC=F'),
]
WORLD_CRYPTO = [
    ('BTC-USD', 'BTC-USD'), ('ETH-USD', 'ETH-USD'), ('SOL-USD', 'SOL-USD'),
    ('XRP-USD', 'XRP-USD'), ('DOGE-USD', 'DOGE-USD'), ('BNB-USD', 'BNB-USD'),
    ('ADA-USD', 'ADA-USD'), ('TRX-USD', 'TRX-USD'), ('LINK-USD', 'LINK-USD'),
    ('DOT-USD', 'DOT-USD'), ('AVAX-USD', 'AVAX-USD'), ('LTC-USD', 'LTC-USD'),
    ('BCH-USD', 'BCH-USD'), ('XLM-USD', 'XLM-USD'), ('ATOM-USD', 'ATOM-USD'),
    ('ETC-USD', 'ETC-USD'), ('FIL-USD', 'FIL-USD'), ('ARB-USD', 'ARB-USD'),
    ('OP-USD', 'OP-USD'), ('NEAR-USD', 'NEAR-USD'), ('ICP-USD', 'ICP-USD'),
    ('HBAR-USD', 'HBAR-USD'), ('VET-USD', 'VET-USD'), ('ALGO-USD', 'ALGO-USD'),
    ('AAVE-USD', 'AAVE-USD'), ('MKR-USD', 'MKR-USD'), ('SUI-USD', 'SUI20947-USD'),
    ('TON-USD', 'TON11419-USD'), ('USDT-USD', 'USDT-USD'), ('USDC-USD', 'USDC-USD'),
    ('CRO-USD', 'CRO-USD'), ('XMR-USD', 'XMR-USD'), ('INJ-USD', 'INJ-USD'),
    ('EGLD-USD', 'EGLD-USD'),
]

YIELD_YF_TICKERS = {'3M': '^IRX', '5Y': '^FVX', '10Y': '^TNX', '30Y': '^TYX'}

FRED_YIELD_SERIES = {'1M': 'DGS1MO', '6M': 'DGS6MO', '1Y': 'DGS1', '2Y': 'DGS2', '20Y': 'DGS20'}

YIELD_TENOR_ORDER = ['1M', '3M', '6M', '1Y', '2Y', '5Y', '10Y', '20Y', '30Y']

FRED_MACRO_SERIES = {
    'FED FUNDS': ('DFF', '%', 2),
    'PCE INFL': ('PCEPI', '%', 1),
    'UNEMPLOY': ('UNRATE', '%', 1),
    'GDP Q/Q': ('A191RL1Q225SBEA', '%', 1),
}

DXY_YF_TICKER = 'DX-Y.NYB'
VIX_YF_TICKER = '^VIX'

PERIOD_MAP = {
    '1D': ('1d', '5m'),
    '5D': ('5d', '15m'),
    '1M': ('1mo', '1d'),
    '3M': ('3mo', '1d'),
    '6M': ('6mo', '1d'),
    'YTD': ('ytd', '1d'),
    '1Y': ('1y', '1d'),
    '5Y': ('5y', '1wk'),
    'MAX': ('max', '1mo'),
}

QUOTES_REFRESH_SEC = 120
# Measured 2026-07-24 on the full 1513-ticker universe: a healthy bulk sweep is ~216 s
# (priced 1506/1513), up from the 45-90 s the 524-ticker universe took. The old 180 s cap
# now sits *below* the healthy cost, which is the exact failure mode ARCHITECTURE.md §5
# documents: every cycle gets cancelled and the quote cache never populates. 420 s keeps
# roughly the same headroom-over-cost ratio the 180/90 cap had. Re-measure and re-tune if
# the universe size changes again -- the rule is "timeout above measured cost, not a guess."
QUOTES_TIMEOUT_SEC = 420

# The bulk quote sweep downloads in batches of this many tickers and publishes each batch
# into the cache as it lands, so the grid fills batch-by-batch (~100 rows at a time) instead
# of staying empty until the whole ~1,500-name sweep finishes. Also bounds per-request
# payload and peak memory. See docs/ARCHITECTURE.md §2.
BULK_QUOTE_CHUNK = 100

# Per-ticker fetch concurrency for the fundamentals/earnings/SEC/news sweeps (the semaphore in
# `main._sweep`). yfinance calls now run genuinely concurrently -- the old `_YF_LOCK` that
# serialised them is gone (measured thread-safe on yfinance 1.5.1; see yf_client.py), so this
# is the real knob for how fast those sweeps fill. 8 is a deliberate balance: an ~8x speedup
# over serial (a full fundamentals sweep drops from ~13 min to ~1.5-2 min) while staying under
# Yahoo's per-IP rate limit. Raising it fills faster but risks throttling (429 -> backoff via
# `_Throttle`), which above some point is net slower -- the documented failure mode. Re-measure
# before pushing it higher. SEC uses the same knob against its own session.
FETCH_CONCURRENCY = 8
FETCH_MAX_RETRIES = 4
RATE_LIMIT_COOLDOWN_SEC = 30
WORLD_REFRESH_SEC = 15
FUNDAMENTALS_REFRESH_SEC = 30 * 60
EARNINGS_REFRESH_SEC = 24 * 60 * 60
# Earnings and fundamentals are both per-ticker yfinance sweeps, each running at
# FETCH_CONCURRENCY. Running them at the same time at cold start doubles the concurrent
# yfinance request load (2x FETCH_CONCURRENCY), which pushes into Yahoo's rate limit, and an
# earnings call (~2.5 s) is ~5x slower than a fundamentals call (~0.5 s) so it delays the
# far-more-visible mc/PE/div/52w/beta fields for little benefit. So the earnings loop waits
# for the first full fundamentals pass before its first run -- but never longer than this cap,
# so a stalled fundamentals sweep can't hold earnings back forever. Earnings is a 24 h tab; a
# delayed first fill is a good trade.
EARNINGS_START_MAX_WAIT_SEC = 30 * 60
ECON_REFRESH_SEC = 60 * 60

HISTORY_CACHE_TTL_SEC = 60

STREAM_ENABLED = _env_bool("ZLCG_STREAM_ENABLED", True)
STREAM_SHARD_SIZE = 90
STREAM_RECONNECT_MAX_SEC = 60

STREAM_PUSH_MS = 250

SEC_ENABLED = _env_bool("ZLCG_SEC_ENABLED", True)
# SEC mandates a real, monitored contact in this header and 403s a request without one
# (sec_client.py) -- env-driven (O4/B1) so a fork or a different deployment can point 403s
# at whoever actually operates it, rather than editing source to change a contact address.
#
# Default is empty, not a shipped address. This module's own default used to be the maintainer's
# personal email, which every deployment that set nothing then sent to SEC on every request --
# a personal-data leak by omission rather than by anyone choosing it. sec_client.available()
# requires this the same way ferc_client/eia_client require their keys, so an unset value
# disables the SEC overlay loudly (see main.py's startup log) instead of shipping a default
# nobody chose. See docs/plans/SECRETS-REMEDIATION-PLAN.md.
SEC_USER_AGENT = _env_str("ZLCG_SEC_USER_AGENT", "")
SEC_REFRESH_SEC = 24 * 60 * 60
SEC_INSIDER_MAX = 15

FERC_ENABLED = _env_bool("ZLCG_FERC_ENABLED", True)
FERC_API_BASE = "https://api.data.ferc.gov/v1"
FERC_REFRESH_SEC = 24 * 60 * 60
FERC_MAX_DATASET_ROWS = 500_000
FERC_TIMEOUT_SEC = (10, 120)
FERC_RATE_LIMIT_PER_HOUR = 1000

EIA_ENABLED = _env_bool("ZLCG_EIA_ENABLED", True)
EIA_API_BASE = "https://api.eia.gov/v2"
EIA_REFRESH_SEC = 24 * 60 * 60
EIA_TIMEOUT_SEC = 20
EIA_PAGE_LENGTH = 5000
EIA_MAX_ROWS_PER_ROUTE = 20_000
EIA_ROUTES = [
    {
        "path": "electricity/retail-sales",
        "candidate_data_columns": ["customers", "price", "revenue", "sales"],
        "preferred_frequency": "annual",
    },
    {
        "path": "electricity/electric-power-operational-data",
        "candidate_data_columns": ["generation", "total-consumption"],
        "preferred_frequency": "annual",
    },
    {
        "path": "electricity/operating-generator-capacity",
        "candidate_data_columns": ["nameplate-capacity-mw", "net-summer-capacity-mw"],
        "preferred_frequency": "monthly",
    },
]

PUC_ENABLED = _env_bool("ZLCG_PUC_ENABLED", True)
PUC_REFRESH_SEC = 24 * 60 * 60
PUC_SYNC_LIMIT = 200
PUC_STATE_SOCRATA_CONFIGS: dict[str, dict] = {}

LLM_ENABLED = _env_bool("ZLCG_LLM_ENABLED", True)
# gpt-oss-20b leads because it actually emits tool calls. Nemotron does so for a single
# trivial tool, but with this codebase's real tool sets it writes an imitation of a call --
# {"tool": "get_financial_data", ...} as message TEXT, naming a tool that does not exist --
# and loops until the round limit. Measured on the modeling copilot's own build_comps prompt:
# gpt-oss-20b called build_comps once and returned a workbook; nemotron produced no tool call
# and no file. It stays as the fallback rather than being dropped, since a wrong-shaped answer
# still beats no answer when the first model is unavailable.
LLM_MODEL = _env_str("ZLCG_LLM_MODEL", "openai/gpt-oss-20b:free")
LLM_MODEL_FALLBACK = _env_str("ZLCG_LLM_MODEL_FALLBACK", "nvidia/nemotron-3-super-120b-a12b:free")
LLM_MAX_TOKENS = _env_int("ZLCG_LLM_MAX_TOKENS", 4000)
LLM_TIMEOUT_SEC = (10, 60)
LLM_MAX_TOOL_ROUNDS = 6
LLM_APP_URL = "https://github.com/zlinecapital/zlcg"
LLM_APP_TITLE = "ZLCG Terminal"
COPILOT_HISTORY_MAX_MSGS = 20

LLM_DAILY_REQUEST_BUDGET = _env_int("ZLCG_LLM_DAILY_REQUEST_BUDGET", 50)
LLM_DAILY_SOFT_STOP_HEADROOM = LLM_MAX_TOOL_ROUNDS
# Per-user ceiling, enforced alongside the account-wide one. On the free tier the account
# gets 50/day, so a single caller must not be able to spend all of it: 12 is two full
# LLM_MAX_TOOL_ROUNDS tool loops, enough for real work, and leaves room for at least three
# other people to do the same. Raise it with the env var when the key goes paid -- see
# RUNBOOK section 9.
LLM_DAILY_REQUEST_BUDGET_PER_USER = _env_int("ZLCG_LLM_DAILY_REQUEST_BUDGET_PER_USER", 12)

NEWS_TOOL_MAX = 15
MOVERS_TOOL_MAX = 10
SEC_FILINGS_TOOL_MAX = 15
SEC_SUBSIDIARIES_TOOL_MAX = 40
FERC_ENTITIES_TOOL_MAX = 20
FERC_AFFILIATES_TOOL_MAX = 25
FERC_FLEET_TOOL_MAX = 25
FERC_AUTHS_TOOL_MAX = 10
FERC_FORM1_TOOL_MAX = 10

FERC_SQL_ALLOWED_OBJECTS = frozenset({
    "ferc_entities", "entity_affiliates", "mbr_authorizations", "gen_assets", "form1_facts",
    "v_company", "v_affiliates", "v_gen_fleet", "v_form1_annual",
})
FERC_SQL_MAX_ROWS = 50
FERC_SQL_TIMEOUT_SEC = 3.0

DOCS_TOOL_MAX_SECTIONS = 3
DOCS_TOOL_MAX_CHARS = 1200

EMBEDDINGS_ENABLED = _env_bool("ZLCG_EMBEDDINGS_ENABLED", True)
EMBEDDINGS_API_URL = "https://api.voyageai.com/v1/embeddings"
EMBEDDINGS_MODEL = "voyage-3.5-lite"
EMBEDDINGS_INPUT_TYPE = True
EMBEDDINGS_BATCH = 16
EMBEDDINGS_RATELIMIT_SLEEP_SEC = 25
EMBEDDINGS_RATELIMIT_MAX_RETRIES = 6
RAG_TOP_K = 3
RAG_CHUNK_CHARS = 1500
RAG_MIN_SCORE = 0.40
SEC_RAG_MAX_CHUNKS_PER_TICKER = 60
RAG_SEC_PREFILTER_K = 8
SEC_RAG_FORMS = ("10-K", "10-Q")

# Stock Analyser (server/risk_analytics.py, server/routers/analysis.py)
# Report generation is one metered LLM request (see llm.run_tools with no tools), cached
# per (ticker, capital, horizon) so switching tabs never re-spends it. Gated the same way
# SEC/MODELING are -- a Python constant, not an env var, checked at router-registration time.
ANALYSIS_ENABLED = _env_bool("ZLCG_ANALYSIS_ENABLED", True)
ANALYSIS_HISTORY_PERIOD = "1Y"  # key into PERIOD_MAP; the lookback for vol/VaR/drawdown/scenarios
ANALYSIS_RISK_FREE_RATE_ANNUAL = 0.04  # Sharpe ratio; not read live off the yield curve yet
ANALYSIS_CACHE_TTL_SEC = 15 * 60
# Bounded, oldest-first eviction (server/analysis_store.py) -- this is keyed by ticker, which
# is user-influenced input, so it must NOT live in the global cache.py dict: that cache has no
# eviction path and is meant only for the fixed, small set of background-swept keys.
ANALYSIS_STORE_MAX_ENTRIES = 300
ANALYSIS_NEWS_MAX = 8
ANALYSIS_FILING_QUERIES = (
    "risk factors",
    "competition and competitive threats",
    "revenue concentration and customer dependence",
    "regulatory and legal proceedings",
)
ANALYSIS_FILING_PASSAGES_PER_QUERY = 3
ANALYSIS_ASK_HISTORY_MAX_MSGS = 20
# Peer-relative valuation (server/peers.py). Wider than the comps DISPLAY table's 3-8 peers
# (MAX_PEER_SUGGESTIONS in routers/model_copilot.py) because a median only gets more honest
# with more names, whereas a table that wide would be unreadable.
ANALYSIS_VALUATION_MAX_PEERS = 12
ANALYSIS_VALUATION_MIN_PEERS = 3

# Filing diff (server/filing_diff.py, server/routers/filing_diff.py)
# Gated by a Python constant at router-registration time, the same way SEC/MODELING/ANALYSIS
# are. One diff costs two full filing fetches -- a 10-K runs 220,000-670,000 characters of
# converted text -- so the store below matters more than most: without it, every panel render
# would re-fetch both documents from EDGAR.
FILING_DIFF_ENABLED = _env_bool("ZLCG_FILING_DIFF_ENABLED", True)
FILING_DIFF_FORMS = ("10-K", "10-Q")
FILING_DIFF_CACHE_TTL_SEC = 6 * 60 * 60
# Bounded and keyed on (ticker, form), which is user-supplied input -- so it lives in a
# KeyedTTLStore rather than cache.py's TTLCache, for the reason analysis_store.py's docstring
# spells out and rule 3.7 states.
FILING_DIFF_STORE_MAX_ENTRIES = 60
# What one API response may carry back per section. Coca-Cola's 10-K produces 413 added and 436
# removed sentences in its financial statements alone; returning all of them would be a
# multi-megabyte payload nobody reads.
FILING_DIFF_MAX_PASSAGES_PER_SECTION = 12
FILING_DIFF_MAX_PASSAGE_CHARS = 1200
# What the summariser is shown. Measured against the sample: the four sections a reader cares
# about (Business, Risk Factors, MD&A, Legal Proceedings) fit inside this comfortably, and the
# financial-statement churn that would otherwise crowd them out does not.
FILING_DIFF_SUMMARY_MAX_CHARS = 24_000
FILING_DIFF_SUMMARY_MAX_SECTIONS = 6
# The model returns as many points as it finds interesting -- twenty, on a real Apple 10-K
# comparison, every one of them citing a real passage. That is not wrong, just unreadable, so
# the response shows the first few and SAYS how many it held back rather than silently trimming.
FILING_DIFF_SUMMARY_MAX_POINTS = 10
# What the AI console's `get_filing_changes` hands back. Tool results go into the transcript on
# every subsequent round (ARCHITECTURE.md section 7), so an uncapped diff would be re-sent with
# every follow-up question until the context filled.
FILING_DIFF_COPILOT_MAX_SECTIONS = 5

# ...and a ceiling on the VOLUME behind those sections, which the section count alone does not
# give. Each section can carry 12 added + 12 removed passages of up to
# FILING_DIFF_MAX_PASSAGE_CHARS plus 12 edit PAIRS, so five sections is comfortably 250 KB --
# appended to `messages` and re-sent on every subsequent round, which is precisely the
# "re-sent with every follow-up question until the context filled" failure the section cap was
# introduced to stop. The HTTP route has budgeted its summariser at 24,000 chars since it was
# written; the tool path had no equivalent.
FILING_DIFF_COPILOT_MAX_CHARS = _env_int("ZLCG_FILING_DIFF_COPILOT_MAX_CHARS", 24_000)

# Compliance audit export (A7, server/routers/compliance.py)
# A record of who used the AI surfaces, when and on what basis -- never the questions asked or
# the answers given, which is server/audit.py's standing doctrine rather than a choice made
# here. Gated the same way ANALYSIS and MODELING are.
COMPLIANCE_EXPORT_ENABLED = _env_bool("ZLCG_COMPLIANCE_EXPORT_ENABLED", True)
COMPLIANCE_EXPORT_DEFAULT_DAYS = 90
# A hard row cap, and the export SAYS when it hits one. A truncated compliance record that does
# not admit to being truncated is worse than no export: it reads as the complete answer.
COMPLIANCE_EXPORT_MAX_ROWS = 5000

# Modeling copilot (server/modeling/, server/routers/model_copilot.py)
# Uploads are parsed in memory and never written to disk, so the caps below are the only
# thing bounding what one request can allocate.
MODELING_ENABLED = _env_bool("ZLCG_MODELING_ENABLED", True)
MODELING_UPLOAD_MAX_BYTES = 2 * 1024 * 1024
MODELING_UPLOAD_EXTS = frozenset({".xlsx", ".csv"})
MODELING_UPLOAD_MAX_ROWS = 400
# --- Request body size (D7, 2.8) -----------------------------------------------------
# A blanket cap on every request body, independent of the per-field checks above -- this is
# what actually stops someone filling the disk with an oversized body before any endpoint's
# own validation runs. Set above MODELING_UPLOAD_MAX_BYTES (2 MiB) so it never rejects a
# legitimate upload before that endpoint's own, tighter check ever sees it.
MAX_REQUEST_BODY_BYTES = 5 * 1024 * 1024  # 5 MiB
MODELING_UPLOAD_MAX_COLS = 24
# 16 rather than 12 so a 13-week cash flow fits. The cap exists to bound sheet width and payload
# size, not to express a view about how many columns a model should have, and 13 weekly columns is
# a standard treasury product. schema.validate reads this rather than carrying its own number --
# it used to hardcode 12 while uploads.py read the constant, so the two could drift apart.
MODELING_MAX_PERIODS = 16
MODELING_MAX_ROWS_PER_SECTION = 40
# Cases BESIDE the base, so 3 means base/upside/downside/stress. Each one adds a column to the
# assumption block; past a handful the block stops being readable and the reader would be better
# served by the sensitivity grid, which varies two drivers continuously.
MODELING_MAX_SCENARIOS = 3
MODELING_MAX_FORECAST_PERIODS = 10
# Workbooks and parsed uploads live in a process-local dict (server/modeling/store.py).
# A restart drops them, which is correct: neither is a record, only a handoff buffer.
MODELING_UPLOAD_TTL_SEC = 60 * 60
MODELING_WORKBOOK_TTL_SEC = 30 * 60
MODELING_STORE_MAX_ENTRIES = 32
MODELING_HISTORY_MAX_MSGS = COPILOT_HISTORY_MAX_MSGS

# Built React client (server/spa.py). Produced by `npm run build` in zentinel-ai/;
# absent in a dev checkout, where Vite serves the frontend and proxies the API here instead.
# Env-driven (O4/B1) only so an unusual deploy layout can relocate it; the default matches
# what `npm run build` actually produces and should not need changing in the common case.
SPA_CLIENT_DIR = _env_str("ZLCG_SPA_CLIENT_DIR", "zentinel-ai/dist/client")
SPA_SHELL_NAME = "_shell.html"

# Marks the session cookie Secure, so the browser withholds it from plain HTTP. Off by
# default because dev runs on http://127.0.0.1 and a Secure cookie there would silently
# never come back. **Set it True for any deployment behind TLS** -- see RUNBOOK §9.
SESSION_COOKIE_SECURE = _env_bool("ZLCG_SESSION_COOKIE_SECURE", False)

# --- Sessions (A9, retired by AUTH12; removed by AUTH8) ---------------------------------
# `SESSION_IDLE_TIMEOUT_DAYS`, `SESSION_TOUCH_INTERVAL_SEC` and `SESSION_TTL_DAYS` used to live
# here and in auth.py. AUTH12 deleted the code that read them -- Supabase owns session lifetime
# now -- and AUTH8 removed the settings themselves.
#
# **Deleting them is the point, not tidiness.** The code was gone, but `ZLCG_SESSION_IDLE_TIMEOUT_DAYS`
# was still documented in `.env.example` and RUNBOOK still explained a 401 in terms of it, so the
# app went on advertising an idle timeout it no longer enforced: an operator raising the value got
# silence, and anyone debugging a 401 was sent after a mechanism that no longer exists. That is
# exactly AUTH8's "two different answers to 'is this session valid'" -- surviving as configuration
# after the second implementation was deleted. Session lifetime is a Supabase project setting now;
# see docs/ARCHITECTURE.md Section 9.
#
# `tests/test_config_env.py::test_every_documented_env_var_is_actually_read_by_the_server` is what
# stops a knob outliving its code this way again.

# --- Registration (A5) -----------------------------------------------------------------
# 'invite' | 'closed' | 'open'. Defaults to invite: an open endpoint on a pre-launch
# product is an account-creation surface with no owner.
REGISTRATION_MODE = _env_str("ZLCG_REGISTRATION_MODE", "invite")

# --- Supabase Auth (AUTH1/AUTH2/AUTH12) -------------------------------------------------
# AUTH1: Supabase Auth is the identity provider (docs/ARCHITECTURE.md Section 9). AUTH12 wired
# server/supabase_auth.py's verifier into auth.get_current_user, so these values are now read
# on every authenticated request rather than by tests alone. A deployment with SUPABASE_URL
# unset cannot authenticate anyone -- which is the honest failure, not a fallback: there is
# deliberately no second credential path (see the Authorization note below).
SUPABASE_URL = _env_str("SUPABASE_URL", "").rstrip("/")
# Supabase's issuer is its project URL plus this fixed path. Overridable only because a
# self-hosted Supabase stack (rare, but real) can put its GoTrue instance somewhere else.
SUPABASE_JWT_ISSUER = _env_str(
    "SUPABASE_JWT_ISSUER", f"{SUPABASE_URL}/auth/v1" if SUPABASE_URL else "")
SUPABASE_JWT_AUD = _env_str("SUPABASE_JWT_AUD", "authenticated")
# A short, explicit allow-list. jwt.decode refuses any algorithm not named here, which is
# what makes alg=none unrepresentable rather than merely unlikely to be sent. ES256 is
# Supabase's current default asymmetric signing key; HS256 (a shared secret, not a JWKS
# fetch) is the legacy option for a project created before Supabase switched defaults.
SUPABASE_JWT_ALGORITHMS = [
    a.strip() for a in _env_str("SUPABASE_JWT_ALGORITHMS", "ES256").split(",") if a.strip()]
SUPABASE_JWKS_CACHE_TTL_SEC = _env_int("SUPABASE_JWKS_CACHE_TTL_SEC", 3600)
SUPABASE_JWT_CLOCK_SKEW_SEC = _env_int("SUPABASE_JWT_CLOCK_SKEW_SEC", 60)

# --- Supabase Auth, the AUTH12 half: what the server needs to TALK to GoTrue ------------
# Two keys of the same severity with different blast radii (AUTH14). The anon key is the
# public one -- it authorises the password grant and the refresh grant and nothing else. The
# service-role key bypasses every check in the project and is needed for exactly one call,
# creating a user (`supabase_client.admin_create_user`). Neither ever reaches the browser,
# because AUTH12 keeps sign-in server-side: there is no Supabase client in the SPA bundle at
# all, which is what makes AUTH3's "only signInWithPassword may ever be enabled" a structural
# property rather than a documented intention.
SUPABASE_ANON_KEY = _env_str("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_ROLE_KEY = _env_str("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_HTTP_TIMEOUT_SEC = _env_int("SUPABASE_HTTP_TIMEOUT_SEC", 10)

# GoTrue's password grant takes an EMAIL. This deployment's identity is a username -- 3-24
# characters, no email column anywhere in `users` (see docs/ARCHITECTURE.md Section 9's
# identifier table) -- so the cutover needs a deterministic username -> email mapping, and
# this is it: `<username>@<domain>`.
#
# The default is a `.invalid` domain on purpose, and it is a stronger choice than a domain the
# deployment owns. RFC 2606 reserves `.invalid` as permanently non-resolvable, so a mistake
# that would otherwise mail a real person -- a provider-side reset template, a confirmation,
# an operator pasting the address into a support tool -- cannot deliver anywhere. Nothing here
# needs deliverability: accounts are created through the admin API with the address
# pre-confirmed (there is no mailbox to confirm from, and AC5's invite codes are what actually
# gates registration), and AUTH4 requires the password-reset flow to be app-owned rather than
# emailed, because only the browser can re-wrap the Olm pickle key.
#
# This address is an internal identifier, never a contact address and never shown in the UI.
# The day real email arrives it arrives as a new, verified column -- not by reinterpreting
# this one.
IDENTITY_EMAIL_DOMAIN = _env_str("ZLCG_IDENTITY_EMAIL_DOMAIN", "users.zlcg.invalid")

# The two cookies AUTH12 introduces, named here so no route invents a spelling of its own.
# `zlcg_at` is the Supabase access token and travels on every request AND on both WebSocket
# handshakes -- a browser WebSocket cannot send an Authorization header, which is the whole
# reason this is a cookie. `zlcg_rt` is the refresh token, path-scoped to the one route that
# uses it so it is not attached to the several hundred other requests a terminal session
# makes. Both HttpOnly: browser JS never sees either value.
ACCESS_COOKIE = "zlcg_at"
REFRESH_COOKIE = "zlcg_rt"
REFRESH_COOKIE_PATH = "/api/auth/refresh"
# How long the refresh cookie is kept. Supabase's own refresh tokens do not expire on a
# schedule the app can read, so this is the app's own ceiling on "stay signed in", matching
# the 30 days the session cookie it replaces already used.
REFRESH_COOKIE_MAX_AGE_SEC = _env_int("ZLCG_REFRESH_COOKIE_MAX_AGE_SEC", 30 * 24 * 3600)

# --- Authorization ---------------------------------------------------------------------
# Deliberately absent: there is no env var that disables authentication. A kill switch for
# auth is a switch that will be found flipped.

# --- Rate limits (A6). Each is (limit, window_seconds). -------------------------------
RL_LOGIN_PER_IP = (_env_int("ZLCG_RL_LOGIN_PER_IP", 10), 15 * 60)
RL_LOGIN_FAILS_PER_USERNAME = (_env_int("ZLCG_RL_LOGIN_FAILS_PER_USERNAME", 5), 15 * 60)
RL_LOGIN_LOCKOUT_SEC = _env_int("ZLCG_RL_LOGIN_LOCKOUT_SEC", 15 * 60)
RL_REGISTER_PER_IP = (_env_int("ZLCG_RL_REGISTER_PER_IP", 5), 60 * 60)
RL_KEYS_PUBLISH_PER_USER = (12, 60 * 60)
RL_KEYS_CLAIM_PER_USER = (60, 60 * 60)
# U4. Two dimensions because they stop different things. Per-IP stops one host mining the
# endpoint for which addresses have accounts (the response is identical either way, but
# volume is still worth bounding). Per-EMAIL stops mailbox-bombing one victim, which an
# IP limit alone does not -- a botnet has as many addresses as it wants.
RL_PASSWORD_RESET_PER_IP = (_env_int("ZLCG_RL_PASSWORD_RESET_PER_IP", 10), 60 * 60)
RL_PASSWORD_RESET_PER_EMAIL = (_env_int("ZLCG_RL_PASSWORD_RESET_PER_EMAIL", 4), 60 * 60)
RL_MESSAGE_SEND_PER_USER = (120, 60 * 60)
# A filing comparison is the most expensive UPSTREAM call this terminal makes on a cache miss:
# a submissions payload (megabytes for a bank -- JPMorgan lists 25,763 filings), then two
# complete filing documents at 220,000 to 1,400,000 characters each. The store holds 60
# entries, so walking the 1,513-ticker universe evicts constantly and every request is a miss.
#
# The blast radius is what makes this a limit rather than a nicety. SEC's fair-access policy
# throttles on the User-Agent, and nothing else in sec_client paces general requests -- the one
# `time.sleep` in that module guards the Form 4 loop only. Getting the deployment's User-Agent
# blocked takes out the grid, the panels and filing search for EVERY user, not just this route.
#
# 120/hour, raised from an initial 30 once the cost was MEASURED against SEC's actual limit
# rather than guessed at. Fair access is 10 requests/second; a comparison costs 3 SEC requests
# in the ordinary case (submissions JSON plus two filing documents) and 5 in the worst
# (JPMorgan-shaped: plus the browse-edgar atom and one paginated chunk). So:
#
#      30/hr ->  90-150 SEC requests/hr = 0.03-0.04 req/s (0.4% of fair access)
#     120/hr -> 360-600 SEC requests/hr = 0.10-0.17 req/s (1.7% of fair access)
#
# 30 sat two orders of magnitude below the constraint it was protecting, and it cut across a
# real use: a sector sweep is 30-60 tickers, so anyone comparing an industry group hit the
# limit mid-sweep. 120 allows two full sweeps an hour and still leaves the User-Agent nowhere
# near being throttled.
#
# What this still does NOT bound is the AGGREGATE -- it is per user, so ten people sweeping at
# once is 1,200 comparisons an hour. Closing that needs an account-wide ceiling beside this one
# (the two-bucket shape llm_budget already uses). Deliberately absent: there is no measurement
# to size it with yet, and an unmeasured global limit is how an outage gets mistaken for a bug.
RL_FILING_DIFF_PER_USER = (_env_int("ZLCG_RL_FILING_DIFF_PER_USER", 120), 60 * 60)
# Bounded and local rather than upstream, so this is looser -- but an export still scans up to
# COMPLIANCE_EXPORT_MAX_ROWS rows, and an admin can ask for every user at once.
RL_COMPLIANCE_EXPORT_PER_USER = (_env_int("ZLCG_RL_COMPLIANCE_EXPORT_PER_USER", 60), 60 * 60)
# D7 (2.8): ciphertext has no length bound today, so an authenticated account can fill the
# disk arbitrarily cheaply. 64 KiB is generous for an Olm-encrypted chat message -- even a
# long text run or an attachment reference stays well under a few KB; anything past this is
# either abuse or a client bug, not a real message.
MAX_MESSAGE_CIPHERTEXT_BYTES = 64 * 1024
# Trusting X-Forwarded-For unconditionally makes every per-IP limit above bypassable with
# one header. Off by default; turn it on only when a reverse proxy you control sets it.
TRUST_PROXY_IP = _env_bool("ZLCG_TRUST_PROXY_IP", False)

# --- Password reset (U4) --------------------------------------------------------------
# Short on purpose. The code travels through email, which is not a confidential channel and
# leaves copies in places nobody controls; a long window is a long time for one of those
# copies to be useful.
PASSWORD_RESET_TTL_SEC = _env_int("ZLCG_PASSWORD_RESET_TTL_SEC", 15 * 60)
# What actually makes six digits safe. A million-guess search is trivial; six tries is not.
# The cap is per ISSUED CODE, so burning it costs an attacker a fresh email each time -- which
# is what RL_PASSWORD_RESET_PER_EMAIL above then bounds.
PASSWORD_RESET_MAX_ATTEMPTS = _env_int("ZLCG_PASSWORD_RESET_MAX_ATTEMPTS", 6)
PASSWORD_RESET_CODE_DIGITS = 6

# --- WebSocket inbound frame cap (RL8). The real bound is uvicorn's --ws-max-size; this is
# defense in depth only, in case a future ASGI server ever ignores that flag.
MAX_WS_INBOUND_FRAME_BYTES = 64 * 1024

# --- One-time keys (D8) ----------------------------------------------------------------
KEYS_MAX_PER_PUBLISH = 100
KEYS_MAX_UNCLAIMED_PER_USER = 200

# --- User directory (D5) ---------------------------------------------------------------
USER_DIRECTORY_MIN_QUERY = 2
USER_DIRECTORY_MAX_RESULTS = 25

# --- Live quote socket (O2) ------------------------------------------------------------
STREAM_MAX_CLIENTS = _env_int("ZLCG_STREAM_MAX_CLIENTS", 64)

# --- WebSocket handshake origin allowlist (AC11) -----------------------------------------
# Comma-separated absolute origins ("https://terminal.example,https://www.terminal.example").
# Empty means "same-origin only", decided by comparing the Origin header's host:port against
# the request's own Host header -- correct for the single-origin deployment this ships as
# (server/spa.py serves the built frontend from the same uvicorn process, so the real browser
# origin IS the request host). Set this explicitly if a reverse proxy rewrites Host, because
# then the comparison is against the proxy's idea of the host and not the browser's.
WS_ALLOWED_ORIGINS = _env_str("ZLCG_WS_ALLOWED_ORIGINS", "")

# Frontend origins allowed to call this API from a DIFFERENT origin (a Vercel-hosted client,
# say). Empty by default, and that default is the supported deployment: uvicorn serves the
# built client itself, so nothing is cross-origin and no CORS headers are sent at all.
#
# Comma-separated exact origins ("https://app.example.com"), never "*". That is not caution --
# the Fetch spec forbids `Access-Control-Allow-Origin: *` together with credentialed requests,
# and every call this frontend makes sends the session cookie. A wildcard here would make
# every authenticated request fail in a way the network tab explains only if you know to look.
CORS_ALLOWED_ORIGINS = _env_str("ZLCG_CORS_ALLOWED_ORIGINS", "")


def cors_origins() -> list[str]:
    return [o.strip().rstrip("/") for o in CORS_ALLOWED_ORIGINS.split(",") if o.strip()]


def session_cookie_samesite() -> str:
    """`none` once a cross-origin frontend is configured, `lax` otherwise.

    A cross-site XHR does not carry a `SameSite=Lax` cookie. The login response would set it,
    the browser would store it, and every subsequent request would arrive anonymous -- a
    failure that looks like "the session does not stick" rather than like a cookie policy.

    `None` is only meaningful with `Secure`, which is why `validate_cors_config()` refuses the
    combination that silently cannot work. Governs the AUTH12 access cookie.
    """
    return "none" if cors_origins() else "lax"


def refresh_cookie_samesite() -> str:
    """`none` once a cross-origin frontend is configured, `strict` otherwise.

    `Strict` blocks the refresh cookie on ANY cross-site request, not only cross-site
    navigation, so a cross-origin frontend's own `fetch` to `/api/auth/refresh` would never
    carry it either -- silent as a 401 on refresh rather than a stuck session.
    """
    return "none" if cors_origins() else "strict"


def validate_cors_config() -> list[str]:
    """Configuration that cannot possibly work, reported at startup instead of at first login.

    Both of these produce a browser-side failure with no server-side error at all: the request
    simply never arrives, or arrives without its cookie. Checked here so the operator learns
    from a log line rather than from a user who cannot sign in.
    """
    problems: list[str] = []
    origins = cors_origins()
    if not origins:
        return problems
    if not SESSION_COOKIE_SECURE:
        problems.append(
            "ZLCG_CORS_ALLOWED_ORIGINS is set but ZLCG_SESSION_COOKIE_SECURE is off -- a "
            "cross-origin session cookie must be SameSite=None, which browsers only accept "
            "with Secure, so every login would appear to succeed and then be ignored")
    for origin in origins:
        if origin == "*":
            problems.append(
                "ZLCG_CORS_ALLOWED_ORIGINS must list exact origins, never '*' -- the Fetch "
                "spec forbids a wildcard on credentialed requests, and every call this "
                "frontend makes sends the session cookie")
        elif not origin.startswith("https://") and not origin.startswith("http://localhost"):
            problems.append(
                f"CORS origin {origin!r} is not https -- a browser blocks a TLS page from "
                "calling a plaintext API as mixed content, so this can only work for local "
                "development")
    return problems

# D9 (2.12): named so `admin_cli.py rotate-secret <name>` and audit.stale_secrets agree on
# the same vocabulary. Deliberately NOT every env var this app reads -- only actual bearer
# credentials. SEC_USER_AGENT is a public descriptive string, not a secret, and doesn't belong
# here.
#
# EMBEDDINGS_API_KEY is tracked, OPENAI_API_KEY (its documented fallback NAME for the same
# credential, server/embeddings.py) deliberately is not: tracking both would double-count one
# secret and report whichever name is unused as perpetually stale.
TRACKED_SECRETS = ("OPENROUTER_API_KEY", "FERC_API_KEY", "EIA_API_KEY", "EMBEDDINGS_API_KEY",
                   "DATABASE_URL", "RESEND_API_KEY")
SECRET_ROTATION_MAX_AGE_DAYS = 90

# --- Housekeeping ----------------------------------------------------------------------
HOUSEKEEPING_REFRESH_SEC = 6 * 60 * 60
AUTH_EVENT_RETENTION_DAYS = _env_int("ZLCG_AUTH_EVENT_RETENTION_DAYS", 90)
USAGE_COUNTER_RETENTION_SEC = 3 * 24 * 60 * 60

# D4 (2.7): a written retention decision, not an assumption. 0 disables automatic pruning --
# messages are kept until a user deletes them (delete_message's scope=me/everyone), which is
# the CURRENT, unchanged behaviour. A number here is what "the retention policy is N days"
# actually means; set it only once that's a real product/legal decision, not a guess made in
# passing while closing a tracker finding.
MESSAGE_RETENTION_DAYS = _env_int("ZLCG_MESSAGE_RETENTION_DAYS", 0)

# --- Interactive API docs (A11) --------------------------------------------------------
# Default OFF. FastAPI's defaults were publicly reachable, and a flag that defaults on
# leaves production insecure until somebody remembers. When on, the docs are additionally
# behind require_admin -- see server/main.py.
DOCS_ENABLED = _env_bool("ZLCG_DOCS_ENABLED", False)

# --- Security headers (A7) -------------------------------------------------------------
# 'off' | 'report' | 'enforce'. Report-only by default because the CSP that this SPA needs
# was derived from the built shell and has not been verified in a browser yet; enforcing an
# untested CSP breaks the terminal in a way that looks like a backend outage.
CSP_MODE = _env_str("ZLCG_CSP_MODE", "report")
# HSTS gets its own flag rather than riding SESSION_COOKIE_SECURE: a max-age sent from a
# dev server pins http://localhost to HTTPS for every other project on that host.
HSTS_ENABLED = _env_bool("ZLCG_HSTS_ENABLED", False)
HSTS_MAX_AGE_SEC = 63072000

NEWS_REFRESH_SEC = 10 * 60
WIRE_REFRESH_SEC = 5 * 60
NEWS_MAX_ITEMS = 200
ALERT_THRESHOLD_PCT = 3.0

# Sequential-workflow rail (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md section 12). Default False so
# the first deploy is a non-event: off, workflow_for() returns an empty workflow for everyone and
# the terminal is byte-identical to today, the same discipline the CSP work used.
WORKFLOW_RAIL_ENABLED = _env_bool("ZLCG_WORKFLOW_RAIL_ENABLED", False)

WIRE_FEEDS = [
    ('Yahoo Finance', 'https://finance.yahoo.com/news/rssindex'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    ('CNBC', 'https://www.cnbc.com/id/100003114/device/rss/rss.html'),
    ('Investing.com', 'https://www.investing.com/rss/news_25.rss'),
    ('Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml'),
]

# --- Deployment (O4/B1) -----------------------------------------------------------------
# 'development' | 'production'. Nothing in this codebase currently branches on it directly --
# DOCS_ENABLED, SESSION_COOKIE_SECURE, HSTS_ENABLED and CSP_MODE above are each their own
# explicit flag, on the belief a single "prod mode" switch that silently toggles five
# unrelated behaviours is itself an operational hazard (the exact thing a deploy checklist
# should catch instead). Kept as a plain label: it's what /api/healthz reports (O3) and what
# a deploy pipeline (O4) or a future per-environment default can key off explicitly.
ZLCG_ENV = _env_str("ZLCG_ENV", "development")

# Where the four remaining SQLite caches (ferc.db, eia.db, puc.db, rag.db) live. Empty string
# (the default) preserves today's behaviour exactly -- each store keeps resolving its path
# relative to the repo root, same as before this existed. Set for a container deploy so the
# data directory is a mounted volume rather than baked into the image layer. `zlcg.db` is NOT
# among them -- it moved to Postgres/Supabase (server/db.py's module docstring), addressed by
# `DATABASE_URL`, not a path under this directory. These four are rebuildable caches and only
# need a persistent volume, not a different backing store.
ZLCG_DATA_DIR = _env_str("ZLCG_DATA_DIR", "")


def data_dir(default: Path) -> Path:
    """O4/B2. Where a store module's SQLite file should live: `ZLCG_DATA_DIR` if set, else
    `default` (each store's own repo-root-relative path, so behaviour is byte-identical to
    before this existed when the env var is unset). One function so all five stores resolve
    it the same way rather than five copies that can drift."""
    return Path(ZLCG_DATA_DIR) if ZLCG_DATA_DIR else default

# --- Observability (O3) -----------------------------------------------------------------
LOG_LEVEL = _env_str("ZLCG_LOG_LEVEL", "INFO")
# OBS7. Cheap (six age_seconds() lookups against an in-memory dict), so a short interval costs
# nothing; short enough that a stalled loop is caught well within its own staleness threshold.
STALENESS_CHECK_REFRESH_SEC = 5 * 60

# PLAT8. A shutdown grace period for the RAG doc-embedding background task, not a promise --
# `asyncio.to_thread` cannot be interrupted mid-thread, so this only bounds how long shutdown
# waits before giving up and abandoning it, never how long the thread itself keeps running.
RAG_SHUTDOWN_GRACE_SEC = _env_int("ZLCG_RAG_SHUTDOWN_GRACE_SEC", 10)

# --- Shared state backend (O1) ----------------------------------------------------------
# 'memory' (default, today's behaviour) | 'redis'. See server/state_backend.py. Flipping this
# is a deliberate, separate decision from everything else in this file -- it only matters once
# more than one process/replica serves traffic, which nothing here does by default
# (DEPLOYMENT-READINESS-SHEET.md's PLAT2 pins replicas to exactly one until this is live).
STATE_BACKEND = _env_str("ZLCG_STATE_BACKEND", "memory")
REDIS_URL = _env_str("ZLCG_REDIS_URL", "")

# --- Release identity (O4/REL1) ---------------------------------------------------------
# No version existed anywhere in this repo before this (package.json's `name` is still the
# scaffold default; no __version__; no pyproject.toml). Baked into the container image as a
# build arg (see Dockerfile) and surfaced on /api/healthz, so "what is running?" is one HTTP
# request instead of a guess. "dev" is the honest answer outside a built image.
GIT_SHA = _env_str("ZLCG_GIT_SHA", "dev")
