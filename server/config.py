"""Static configuration: ticker universe, period mapping, FRED series, refresh intervals.

The company universe (rank, symbol, name, sector) is moved here from index.html's
old RAW_UNIVERSE array -- sector/rank aren't standardized fields yfinance exposes
reliably for all names, so we keep our own mapping and merge in live data by ticker.

The first 100 entries are a hand-curated "megacap" set kept in a fixed display order;
entries 101-515 are the rest of the current S&P 500 (sourced from Wikipedia's constituent
table, deduped against the curated set, sector-mapped onto our 7-color taxonomy, and
alphabetized) so the universe covers virtually the whole index rather than a fixed 100.

Entries 516+ are NOT index constituents. They are FERC-jurisdictional utilities added
because the FERC pipeline holds a regulatory record for them, which is unreachable in the
UI unless the ticker is in the universe. The universe is therefore "S&P 500 plus names we
have differentiated data on" rather than a pure index mirror -- if that distinction ever
matters to a caller, filter on rank <= 515.
"""

# (rank, symbol, name, sector)
UNIVERSE = [
    (1, 'AAPL', 'Apple Inc', 'Tech'), (2, 'NVDA', 'NVIDIA Corp', 'Tech'), (3, 'MSFT', 'Microsoft', 'Tech'),
    (4, 'AMZN', 'Amazon.com', 'Tech'), (5, 'GOOGL', 'Alphabet Inc', 'Comm'), (6, 'META', 'Meta Platforms', 'Comm'),
    (7, 'TSLA', 'Tesla Inc', 'Consumer'), (8, 'LLY', 'Eli Lilly', 'Health'), (9, 'JPM', 'JPMorgan Chase', 'Finance'),
    (10, 'V', 'Visa Inc', 'Finance'), (11, 'TSM', 'Taiwan Semicond', 'Tech'), (12, 'WMT', 'Walmart Inc', 'Consumer'),
    (13, 'AVGO', 'Broadcom Inc', 'Tech'), (14, 'COST', 'Costco Wholesale', 'Consumer'), (15, 'MA', 'Mastercard', 'Finance'),
    (16, 'NFLX', 'Netflix Inc', 'Comm'), (17, 'XOM', 'Exxon Mobil', 'Energy'), (18, 'ORCL', 'Oracle Corp', 'Tech'),
    (19, 'AMD', 'Adv Micro Dev', 'Tech'), (20, 'GS', 'Goldman Sachs', 'Finance'), (21, 'BAC', 'Bank of America', 'Finance'),
    (22, 'JNJ', 'Johnson & Johnson', 'Health'), (23, 'ABBV', 'AbbVie Inc', 'Health'), (24, 'CVX', 'Chevron Corp', 'Energy'),
    (25, 'CRM', 'Salesforce', 'Tech'), (26, 'KO', 'Coca-Cola Co', 'Consumer'), (27, 'WFC', 'Wells Fargo', 'Finance'),
    (28, 'MRK', 'Merck & Co', 'Health'), (29, 'NEE', 'NextEra Energy', 'Energy'), (30, 'PEP', 'PepsiCo Inc', 'Consumer'),
    (31, 'PFE', 'Pfizer Inc', 'Health'), (32, 'UNH', 'UnitedHealth Grp', 'Health'), (33, 'DIS', 'Walt Disney Co', 'Consumer'),
    (34, 'INTC', 'Intel Corp', 'Tech'), (35, 'CSCO', 'Cisco Systems', 'Tech'), (36, 'IBM', 'IBM Corp', 'Indust'),
    (37, 'TXN', 'Texas Instruments', 'Tech'), (38, 'SPGI', 'S&P Global', 'Finance'), (39, 'AMGN', 'Amgen Inc', 'Health'),
    (40, 'HON', 'Honeywell Intl', 'Indust'), (41, 'RTX', 'RTX Corp', 'Indust'), (42, 'UNP', 'Union Pacific', 'Indust'),
    (43, 'BKNG', 'Booking Holdings', 'Consumer'), (44, 'NOW', 'ServiceNow', 'Tech'), (45, 'SYK', 'Stryker Corp', 'Health'),
    (46, 'CME', 'CME Group', 'Finance'), (47, 'LRCX', 'Lam Research', 'Tech'), (48, 'AMAT', 'Applied Materials', 'Tech'),
    (49, 'GILD', 'Gilead Sciences', 'Health'), (50, 'ADI', 'Analog Devices', 'Tech'), (51, 'BX', 'Blackstone Inc', 'Finance'),
    (52, 'SCHW', 'Charles Schwab', 'Finance'), (53, 'C', 'Citigroup Inc', 'Finance'), (54, 'MS', 'Morgan Stanley', 'Finance'),
    (55, 'MO', 'Altria Group', 'Consumer'), (56, 'T', 'AT&T Inc', 'Comm'), (57, 'VZ', 'Verizon Comms', 'Comm'),
    (58, 'CMCSA', 'Comcast Corp', 'Comm'), (59, 'TMO', 'Thermo Fisher', 'Health'), (60, 'DHR', 'Danaher Corp', 'Health'),
    (61, 'BMY', 'Bristol Myers', 'Health'), (62, 'ISRG', 'Intuitive Surgical', 'Health'), (63, 'CI', 'Cigna Group', 'Health'),
    (64, 'EQIX', 'Equinix Inc', 'Tech'), (65, 'MCO', "Moody's Corp", 'Finance'), (66, 'DE', 'Deere & Co', 'Indust'),
    (67, 'CAT', 'Caterpillar', 'Indust'), (68, 'MMM', '3M Company', 'Indust'), (69, 'GE', 'GE Aerospace', 'Indust'),
    (70, 'BA', 'Boeing Co', 'Indust'), (71, 'REGN', 'Regeneron Pharma', 'Health'), (72, 'VRTX', 'Vertex Pharma', 'Health'),
    (73, 'PLD', 'Prologis', 'Finance'), (74, 'F', 'Ford Motor', 'Consumer'), (75, 'GM', 'General Motors', 'Consumer'),
    (76, 'UBER', 'Uber Technologies', 'Tech'), (77, 'ABNB', 'Airbnb Inc', 'Consumer'), (78, 'PLTR', 'Palantir Tech', 'Tech'),
    (79, 'SNOW', 'Snowflake Inc', 'Tech'), (80, 'COIN', 'Coinbase Global', 'Finance'), (81, 'XYZ', 'Block Inc', 'Tech'),
    (82, 'PYPL', 'PayPal Holdings', 'Tech'), (83, 'SHOP', 'Shopify Inc', 'Tech'), (84, 'NET', 'Cloudflare', 'Tech'),
    (85, 'CRWD', 'CrowdStrike', 'Tech'), (86, 'PANW', 'Palo Alto Ntwks', 'Tech'), (87, 'DDOG', 'Datadog Inc', 'Tech'),
    (88, 'ZS', 'Zscaler Inc', 'Tech'), (89, 'ARM', 'ARM Holdings', 'Tech'), (90, 'SMCI', 'Super Micro Comp', 'Tech'),
    (91, 'CEG', 'Constellation Enrg', 'Energy'), (92, 'MDLZ', 'Mondelez Intl', 'Consumer'), (93, 'SPCE', 'Virgin Galactic', 'Consumer'),
    (94, 'RIVN', 'Rivian Auto', 'Consumer'), (95, 'NIO', 'NIO Inc', 'Consumer'), (96, 'LCID', 'Lucid Group', 'Consumer'),
    (97, 'RBLX', 'Roblox Corp', 'Consumer'), (98, 'OKTA', 'Okta Inc', 'Tech'), (99, 'MPWR', 'Monolithic Power', 'Tech'),
    (100, 'PSA', 'Public Storage', 'Finance'), (101, 'A', 'Agilent Technologies', 'Health'), (102, 'ABT', 'Abbott Laboratories', 'Health'),
    (103, 'ACGL', 'Arch Capital Group', 'Finance'), (104, 'ACN', 'Accenture', 'Tech'), (105, 'ADBE', 'Adobe Inc.', 'Tech'),
    (106, 'ADM', 'Archer Daniels Midland', 'Consumer'), (107, 'ADP', 'Automatic Data Processing', 'Indust'), (108, 'ADSK', 'Autodesk', 'Tech'),
    (109, 'AEE', 'Ameren', 'Energy'), (110, 'AEP', 'American Electric Power', 'Energy'), (111, 'AES', 'AES Corporation', 'Energy'),
    (112, 'AFL', 'Aflac', 'Finance'), (113, 'AIG', 'American International Group', 'Finance'), (114, 'AIZ', 'Assurant', 'Finance'),
    (115, 'AJG', 'Arthur J. Gallagher & Co.', 'Finance'), (116, 'AKAM', 'Akamai Technologies', 'Tech'), (117, 'ALB', 'Albemarle Corporation', 'Indust'),
    (118, 'ALGN', 'Align Technology', 'Health'), (119, 'ALL', 'Allstate', 'Finance'), (120, 'ALLE', 'Allegion', 'Indust'),
    (121, 'AMCR', 'Amcor', 'Indust'), (122, 'AME', 'Ametek', 'Indust'), (123, 'AMP', 'Ameriprise Financial', 'Finance'),
    (124, 'AMT', 'American Tower', 'Finance'), (125, 'ANET', 'Arista Networks', 'Tech'), (126, 'AON', 'Aon plc', 'Finance'),
    (127, 'AOS', 'A. O. Smith', 'Indust'), (128, 'APA', 'APA Corporation', 'Energy'), (129, 'APD', 'Air Products', 'Indust'),
    (130, 'APH', 'Amphenol', 'Tech'), (131, 'APO', 'Apollo Global Management', 'Finance'), (132, 'APP', 'AppLovin', 'Tech'),
    (133, 'APTV', 'Aptiv', 'Consumer'), (134, 'ARE', 'Alexandria Real Estate Equities', 'Finance'), (135, 'ARES', 'Ares Management', 'Finance'),
    (136, 'ATO', 'Atmos Energy', 'Energy'), (137, 'AVB', 'AvalonBay Communities', 'Finance'), (138, 'AVY', 'Avery Dennison', 'Indust'),
    (139, 'AWK', 'American Water Works', 'Energy'), (140, 'AXON', 'Axon Enterprise', 'Indust'), (141, 'AXP', 'American Express', 'Finance'),
    (142, 'AZO', 'AutoZone', 'Consumer'), (143, 'BALL', 'Ball Corporation', 'Indust'), (144, 'BAX', 'Baxter International', 'Health'),
    (145, 'BBY', 'Best Buy', 'Consumer'), (146, 'BDX', 'Becton Dickinson', 'Health'), (147, 'BEN', 'Franklin Resources', 'Finance'),
    (148, 'BF-B', 'Brown–Forman', 'Consumer'), (149, 'BG', 'Bunge Global', 'Consumer'), (150, 'BIIB', 'Biogen', 'Health'),
    (151, 'BKR', 'Baker Hughes', 'Energy'), (152, 'BLDR', 'Builders FirstSource', 'Indust'), (153, 'BLK', 'BlackRock', 'Finance'),
    (154, 'BNY', 'BNY Mellon', 'Finance'), (155, 'BR', 'Broadridge Financial Solutions', 'Indust'), (156, 'BRK-B', 'Berkshire Hathaway', 'Finance'),
    (157, 'BRO', 'Brown & Brown', 'Finance'), (158, 'BSX', 'Boston Scientific', 'Health'), (159, 'BXP', 'BXP, Inc.', 'Finance'),
    (160, 'CAH', 'Cardinal Health', 'Health'), (161, 'CARR', 'Carrier Global', 'Indust'), (162, 'CASY', "Casey's", 'Consumer'),
    (163, 'CB', 'Chubb Limited', 'Finance'), (164, 'CBOE', 'Cboe Global Markets', 'Finance'), (165, 'CBRE', 'CBRE Group', 'Finance'),
    (166, 'CCI', 'Crown Castle', 'Finance'), (167, 'CCL', 'Carnival Corporation', 'Consumer'), (168, 'CDNS', 'Cadence Design Systems', 'Tech'),
    (169, 'CDW', 'CDW Corporation', 'Tech'), (170, 'CF', 'CF Industries', 'Indust'), (171, 'CFG', 'Citizens Financial Group', 'Finance'),
    (172, 'CHD', 'Church & Dwight', 'Consumer'), (173, 'CHRW', 'C.H. Robinson', 'Indust'), (174, 'CHTR', 'Charter Communications', 'Comm'),
    (175, 'CIEN', 'Ciena', 'Tech'), (176, 'CINF', 'Cincinnati Financial', 'Finance'), (177, 'CL', 'Colgate-Palmolive', 'Consumer'),
    (178, 'CLX', 'Clorox', 'Consumer'), (179, 'CMG', 'Chipotle Mexican Grill', 'Consumer'), (180, 'CMI', 'Cummins', 'Indust'),
    (181, 'CMS', 'CMS Energy', 'Energy'), (182, 'CNC', 'Centene Corporation', 'Health'), (183, 'CNP', 'CenterPoint Energy', 'Energy'),
    (184, 'COF', 'Capital One', 'Finance'), (185, 'COHR', 'Coherent Corp.', 'Tech'), (186, 'COO', 'Cooper Companies (The)', 'Health'),
    (187, 'COP', 'ConocoPhillips', 'Energy'), (188, 'COR', 'Cencora', 'Health'), (189, 'CPAY', 'Corpay', 'Finance'),
    (190, 'CPRT', 'Copart', 'Indust'), (191, 'CPT', 'Camden Property Trust', 'Finance'), (192, 'CRH', 'CRH plc', 'Indust'),
    (193, 'CRL', 'Charles River Laboratories', 'Health'), (194, 'CSGP', 'CoStar Group', 'Finance'), (195, 'CSX', 'CSX Corporation', 'Indust'),
    (196, 'CTAS', 'Cintas', 'Indust'), (197, 'CTSH', 'Cognizant', 'Tech'), (198, 'CTVA', 'Corteva', 'Indust'),
    (199, 'CVNA', 'Carvana', 'Consumer'), (200, 'CVS', 'CVS Health', 'Health'), (201, 'D', 'Dominion Energy', 'Energy'),
    (202, 'DAL', 'Delta Air Lines', 'Indust'), (203, 'DASH', 'DoorDash', 'Consumer'), (204, 'DD', 'DuPont', 'Indust'),
    (205, 'DECK', 'Deckers Brands', 'Consumer'), (206, 'DELL', 'Dell Technologies', 'Tech'), (207, 'DG', 'Dollar General', 'Consumer'),
    (208, 'DGX', 'Quest Diagnostics', 'Health'), (209, 'DHI', 'D. R. Horton', 'Consumer'), (210, 'DLR', 'Digital Realty', 'Finance'),
    (211, 'DLTR', 'Dollar Tree', 'Consumer'), (212, 'DOC', 'Healthpeak Properties', 'Finance'), (213, 'DOV', 'Dover Corporation', 'Indust'),
    (214, 'DOW', 'Dow Inc.', 'Indust'), (215, 'DPZ', "Domino's", 'Consumer'), (216, 'DRI', 'Darden Restaurants', 'Consumer'),
    (217, 'DTE', 'DTE Energy', 'Energy'), (218, 'DUK', 'Duke Energy', 'Energy'), (219, 'DVA', 'DaVita', 'Health'),
    (220, 'DVN', 'Devon Energy', 'Energy'), (221, 'DXCM', 'Dexcom', 'Health'), (222, 'EA', 'Electronic Arts', 'Comm'),
    (223, 'EBAY', 'eBay Inc.', 'Consumer'), (224, 'ECHO', 'EchoStar', 'Comm'), (225, 'ECL', 'Ecolab', 'Indust'),
    (226, 'ED', 'Consolidated Edison', 'Energy'), (227, 'EFX', 'Equifax', 'Indust'), (228, 'EG', 'Everest Group', 'Finance'),
    (229, 'EIX', 'Edison International', 'Energy'), (230, 'EL', 'Estée Lauder Companies (The)', 'Consumer'), (231, 'ELV', 'Elevance Health', 'Health'),
    (232, 'EME', 'Emcor', 'Indust'), (233, 'EMR', 'Emerson Electric', 'Indust'), (234, 'EOG', 'EOG Resources', 'Energy'),
    (235, 'EQR', 'Equity Residential', 'Finance'), (236, 'EQT', 'EQT Corporation', 'Energy'), (237, 'ERIE', 'Erie Indemnity', 'Finance'),
    (238, 'ES', 'Eversource Energy', 'Energy'), (239, 'ESS', 'Essex Property Trust', 'Finance'), (240, 'ETN', 'Eaton Corporation', 'Indust'),
    (241, 'ETR', 'Entergy', 'Energy'), (242, 'EVRG', 'Evergy', 'Energy'), (243, 'EW', 'Edwards Lifesciences', 'Health'),
    (244, 'EXC', 'Exelon', 'Energy'), (245, 'EXE', 'Expand Energy', 'Energy'), (246, 'EXPD', 'Expeditors International', 'Indust'),
    (247, 'EXPE', 'Expedia Group', 'Consumer'), (248, 'EXR', 'Extra Space Storage', 'Finance'), (249, 'FANG', 'Diamondback Energy', 'Energy'),
    (250, 'FAST', 'Fastenal', 'Indust'), (251, 'FCX', 'Freeport-McMoRan', 'Indust'), (252, 'FDS', 'FactSet', 'Finance'),
    (253, 'FDX', 'FedEx', 'Indust'), (254, 'FDXF', 'FedEx Freight', 'Indust'), (255, 'FE', 'FirstEnergy', 'Energy'),
    (256, 'FFIV', 'F5, Inc.', 'Tech'), (257, 'FICO', 'Fair Isaac', 'Tech'), (258, 'FIS', 'Fidelity National Information Services', 'Finance'),
    (259, 'FISV', 'Fiserv', 'Finance'), (260, 'FITB', 'Fifth Third Bancorp', 'Finance'), (261, 'FIX', 'Comfort Systems USA', 'Indust'),
    (262, 'FLEX', 'Flex Ltd.', 'Tech'), (263, 'FOX', 'Fox Corporation (Class B)', 'Comm'), (264, 'FOXA', 'Fox Corporation (Class A)', 'Comm'),
    (265, 'FRT', 'Federal Realty Investment Trust', 'Finance'), (266, 'FSLR', 'First Solar', 'Tech'), (267, 'FTNT', 'Fortinet', 'Tech'),
    (268, 'FTV', 'Fortive', 'Indust'), (269, 'GD', 'General Dynamics', 'Indust'), (270, 'GDDY', 'GoDaddy', 'Tech'),
    (271, 'GEHC', 'GE HealthCare', 'Health'), (272, 'GEN', 'Gen Digital', 'Tech'), (273, 'GEV', 'GE Vernova', 'Indust'),
    (274, 'GIS', 'General Mills', 'Consumer'), (275, 'GL', 'Globe Life', 'Finance'), (276, 'GLW', 'Corning Inc.', 'Tech'),
    (277, 'GNRC', 'Generac', 'Indust'), (278, 'GOOG', 'Alphabet Inc. (Class C)', 'Comm'), (279, 'GPC', 'Genuine Parts Company', 'Consumer'),
    (280, 'GPN', 'Global Payments', 'Finance'), (281, 'GRMN', 'Garmin', 'Consumer'), (282, 'GWW', 'W. W. Grainger', 'Indust'),
    (283, 'HAL', 'Halliburton', 'Energy'), (284, 'HAS', 'Hasbro', 'Consumer'), (285, 'HBAN', 'Huntington Bancshares', 'Finance'),
    (286, 'HCA', 'HCA Healthcare', 'Health'), (287, 'HD', 'Home Depot (The)', 'Consumer'), (288, 'HIG', 'Hartford (The)', 'Finance'),
    (289, 'HII', 'Huntington Ingalls Industries', 'Indust'), (290, 'HLT', 'Hilton Worldwide', 'Consumer'), (291, 'HONA', 'Honeywell Aerospace', 'Indust'),
    (292, 'HOOD', 'Robinhood Markets', 'Finance'), (293, 'HPE', 'Hewlett Packard Enterprise', 'Tech'), (294, 'HPQ', 'HP Inc.', 'Tech'),
    (295, 'HRL', 'Hormel Foods', 'Consumer'), (296, 'HSIC', 'Henry Schein', 'Health'), (297, 'HST', 'Host Hotels & Resorts', 'Finance'),
    (298, 'HSY', 'Hershey Company (The)', 'Consumer'), (299, 'HUBB', 'Hubbell Incorporated', 'Indust'), (300, 'HUM', 'Humana', 'Health'),
    (301, 'HWM', 'Howmet Aerospace', 'Indust'), (302, 'IBKR', 'Interactive Brokers', 'Finance'), (303, 'ICE', 'Intercontinental Exchange', 'Finance'),
    (304, 'IDXX', 'Idexx Laboratories', 'Health'), (305, 'IEX', 'IDEX Corporation', 'Indust'), (306, 'IFF', 'International Flavors & Fragrances', 'Indust'),
    (307, 'INCY', 'Incyte', 'Health'), (308, 'INTU', 'Intuit', 'Tech'), (309, 'INVH', 'Invitation Homes', 'Finance'),
    (310, 'IP', 'International Paper', 'Indust'), (311, 'IQV', 'IQVIA', 'Health'), (312, 'IR', 'Ingersoll Rand', 'Indust'),
    (313, 'IRM', 'Iron Mountain', 'Finance'), (314, 'IT', 'Gartner', 'Tech'), (315, 'ITW', 'Illinois Tool Works', 'Indust'),
    (316, 'IVZ', 'Invesco', 'Finance'), (317, 'J', 'Jacobs Solutions', 'Indust'), (318, 'JBHT', 'J.B. Hunt', 'Indust'),
    (319, 'JBL', 'Jabil', 'Tech'), (320, 'JCI', 'Johnson Controls', 'Indust'), (321, 'JKHY', 'Jack Henry & Associates', 'Finance'),
    (322, 'KDP', 'Keurig Dr Pepper', 'Consumer'), (323, 'KEY', 'KeyCorp', 'Finance'), (324, 'KEYS', 'Keysight Technologies', 'Tech'),
    (325, 'KHC', 'Kraft Heinz', 'Consumer'), (326, 'KIM', 'Kimco Realty', 'Finance'), (327, 'KKR', 'KKR & Co.', 'Finance'),
    (328, 'KLAC', 'KLA Corporation', 'Tech'), (329, 'KMB', 'Kimberly-Clark', 'Consumer'), (330, 'KMI', 'Kinder Morgan', 'Energy'),
    (331, 'KR', 'Kroger', 'Consumer'), (332, 'KVUE', 'Kenvue', 'Consumer'), (333, 'L', 'Loews Corporation', 'Finance'),
    (334, 'LDOS', 'Leidos', 'Indust'), (335, 'LEN', 'Lennar', 'Consumer'), (336, 'LH', 'Labcorp', 'Health'),
    (337, 'LHX', 'L3Harris', 'Indust'), (338, 'LII', 'Lennox International', 'Indust'), (339, 'LIN', 'Linde plc', 'Indust'),
    (340, 'LITE', 'Lumentum', 'Tech'), (341, 'LMT', 'Lockheed Martin', 'Indust'), (342, 'LNT', 'Alliant Energy', 'Energy'),
    (343, 'LOW', "Lowe's", 'Consumer'), (344, 'LULU', 'Lululemon Athletica', 'Consumer'), (345, 'LUV', 'Southwest Airlines', 'Indust'),
    (346, 'LVS', 'Las Vegas Sands', 'Consumer'), (347, 'LYB', 'LyondellBasell', 'Indust'), (348, 'LYV', 'Live Nation Entertainment', 'Comm'),
    (349, 'MAA', 'Mid-America Apartment Communities', 'Finance'), (350, 'MAR', 'Marriott International', 'Consumer'), (351, 'MAS', 'Masco', 'Indust'),
    (352, 'MCD', "McDonald's", 'Consumer'), (353, 'MCHP', 'Microchip Technology', 'Tech'), (354, 'MCK', 'McKesson Corporation', 'Health'),
    (355, 'MDT', 'Medtronic', 'Health'), (356, 'MET', 'MetLife', 'Finance'), (357, 'MGM', 'MGM Resorts', 'Consumer'),
    (358, 'MKC', 'McCormick & Company', 'Consumer'), (359, 'MLM', 'Martin Marietta Materials', 'Indust'), (360, 'MNST', 'Monster Beverage', 'Consumer'),
    (361, 'MOS', 'Mosaic Company (The)', 'Indust'), (362, 'MPC', 'Marathon Petroleum', 'Energy'), (363, 'MRNA', 'Moderna', 'Health'),
    (364, 'MRSH', 'Marsh McLennan', 'Finance'), (365, 'MRVL', 'Marvell Technology', 'Tech'), (366, 'MSCI', 'MSCI Inc.', 'Finance'),
    (367, 'MSI', 'Motorola Solutions', 'Tech'), (368, 'MTB', 'M&T Bank', 'Finance'), (369, 'MTD', 'Mettler Toledo', 'Health'),
    (370, 'MU', 'Micron Technology', 'Tech'), (371, 'NCLH', 'Norwegian Cruise Line Holdings', 'Consumer'), (372, 'NDAQ', 'Nasdaq, Inc.', 'Finance'),
    (373, 'NDSN', 'Nordson Corporation', 'Indust'), (374, 'NEM', 'Newmont', 'Indust'), (375, 'NI', 'NiSource', 'Energy'),
    (376, 'NKE', 'Nike, Inc.', 'Consumer'), (377, 'NOC', 'Northrop Grumman', 'Indust'), (378, 'NRG', 'NRG Energy', 'Energy'),
    (379, 'NSC', 'Norfolk Southern', 'Indust'), (380, 'NTAP', 'NetApp', 'Tech'), (381, 'NTRS', 'Northern Trust', 'Finance'),
    (382, 'NUE', 'Nucor', 'Indust'), (383, 'NVR', 'NVR, Inc.', 'Consumer'), (384, 'NWS', 'News Corp (Class B)', 'Comm'),
    (385, 'NWSA', 'News Corp (Class A)', 'Comm'), (386, 'NXPI', 'NXP Semiconductors', 'Tech'), (387, 'O', 'Realty Income', 'Finance'),
    (388, 'ODFL', 'Old Dominion', 'Indust'), (389, 'OKE', 'Oneok', 'Energy'), (390, 'OMC', 'Omnicom Group', 'Comm'),
    (391, 'ON', 'ON Semiconductor', 'Tech'), (392, 'ORLY', 'O’Reilly Automotive', 'Consumer'), (393, 'OTIS', 'Otis Worldwide', 'Indust'),
    (394, 'OXY', 'Occidental Petroleum', 'Energy'), (395, 'PAYX', 'Paychex', 'Indust'), (396, 'PCAR', 'Paccar', 'Indust'),
    (397, 'PCG', 'PG&E Corporation', 'Energy'), (398, 'PEG', 'Public Service Enterprise Group', 'Energy'), (399, 'PFG', 'Principal Financial Group', 'Finance'),
    (400, 'PG', 'Procter & Gamble', 'Consumer'), (401, 'PGR', 'Progressive Corporation', 'Finance'), (402, 'PH', 'Parker Hannifin', 'Indust'),
    (403, 'PHM', 'PulteGroup', 'Consumer'), (404, 'PKG', 'Packaging Corporation of America', 'Indust'), (405, 'PM', 'Philip Morris International', 'Consumer'),
    (406, 'PNC', 'PNC Financial Services', 'Finance'), (407, 'PNR', 'Pentair', 'Indust'), (408, 'PNW', 'Pinnacle West Capital', 'Energy'),
    (409, 'PODD', 'Insulet Corporation', 'Health'), (410, 'PPG', 'PPG Industries', 'Indust'), (411, 'PPL', 'PPL Corporation', 'Energy'),
    (412, 'PRU', 'Prudential Financial', 'Finance'), (413, 'PSKY', 'Paramount Skydance Corporation', 'Comm'), (414, 'PSX', 'Phillips 66', 'Energy'),
    (415, 'PTC', 'PTC Inc.', 'Tech'), (416, 'PWR', 'Quanta Services', 'Indust'), (417, 'Q', 'Qnity Electronics', 'Tech'),
    (418, 'QCOM', 'Qualcomm', 'Tech'), (419, 'RCL', 'Royal Caribbean Group', 'Consumer'), (420, 'REG', 'Regency Centers', 'Finance'),
    (421, 'RF', 'Regions Financial Corporation', 'Finance'), (422, 'RJF', 'Raymond James Financial', 'Finance'), (423, 'RL', 'Ralph Lauren Corporation', 'Consumer'),
    (424, 'RMD', 'ResMed', 'Health'), (425, 'ROK', 'Rockwell Automation', 'Indust'), (426, 'ROL', 'Rollins, Inc.', 'Indust'),
    (427, 'ROP', 'Roper Technologies', 'Tech'), (428, 'ROST', 'Ross Stores', 'Consumer'), (429, 'RSG', 'Republic Services', 'Indust'),
    (430, 'RVTY', 'Revvity', 'Health'), (431, 'SBAC', 'SBA Communications', 'Finance'), (432, 'SBUX', 'Starbucks', 'Consumer'),
    (433, 'SHW', 'Sherwin-Williams', 'Indust'), (434, 'SJM', 'J.M. Smucker Company (The)', 'Consumer'), (435, 'SLB', 'Schlumberger', 'Energy'),
    (436, 'SNA', 'Snap-on', 'Indust'), (437, 'SNDK', 'Sandisk', 'Tech'), (438, 'SNPS', 'Synopsys', 'Tech'),
    (439, 'SO', 'Southern Company', 'Energy'), (440, 'SOLV', 'Solventum', 'Health'), (441, 'SPG', 'Simon Property Group', 'Finance'),
    (442, 'SRE', 'Sempra', 'Energy'), (443, 'STE', 'Steris', 'Health'), (444, 'STLD', 'Steel Dynamics', 'Indust'),
    (445, 'STT', 'State Street Corporation', 'Finance'), (446, 'STX', 'Seagate Technology', 'Tech'), (447, 'STZ', 'Constellation Brands', 'Consumer'),
    (448, 'SW', 'Smurfit Westrock', 'Indust'), (449, 'SWK', 'Stanley Black & Decker', 'Indust'), (450, 'SWKS', 'Skyworks Solutions', 'Tech'),
    (451, 'SYF', 'Synchrony Financial', 'Finance'), (452, 'SYY', 'Sysco', 'Consumer'), (453, 'TAP', 'Molson Coors Beverage Company', 'Consumer'),
    (454, 'TDG', 'TransDigm Group', 'Indust'), (455, 'TDY', 'Teledyne Technologies', 'Tech'), (456, 'TECH', 'Bio-Techne', 'Health'),
    (457, 'TEL', 'TE Connectivity', 'Tech'), (458, 'TER', 'Teradyne', 'Tech'), (459, 'TFC', 'Truist Financial', 'Finance'),
    (460, 'TGT', 'Target Corporation', 'Consumer'), (461, 'TJX', 'TJX Companies', 'Consumer'), (462, 'TKO', 'TKO Group Holdings', 'Comm'),
    (463, 'TMUS', 'T-Mobile US', 'Comm'), (464, 'TPL', 'Texas Pacific Land Corporation', 'Energy'), (465, 'TPR', 'Tapestry, Inc.', 'Consumer'),
    (466, 'TRGP', 'Targa Resources', 'Energy'), (467, 'TRMB', 'Trimble Inc.', 'Tech'), (468, 'TROW', 'T. Rowe Price', 'Finance'),
    (469, 'TRV', 'Travelers Companies (The)', 'Finance'), (470, 'TSCO', 'Tractor Supply', 'Consumer'), (471, 'TSN', 'Tyson Foods', 'Consumer'),
    (472, 'TT', 'Trane Technologies', 'Indust'), (473, 'TTD', 'Trade Desk (The)', 'Comm'), (474, 'TTWO', 'Take-Two Interactive', 'Comm'),
    (475, 'TXT', 'Textron', 'Indust'), (476, 'TYL', 'Tyler Technologies', 'Tech'), (477, 'UAL', 'United Airlines Holdings', 'Indust'),
    (478, 'UDR', 'UDR, Inc.', 'Finance'), (479, 'UHS', 'Universal Health Services', 'Health'), (480, 'ULTA', 'Ulta Beauty', 'Consumer'),
    (481, 'UPS', 'United Parcel Service', 'Indust'), (482, 'URI', 'United Rentals', 'Indust'), (483, 'USB', 'U.S. Bancorp', 'Finance'),
    (484, 'VEEV', 'Veeva Systems', 'Health'), (485, 'VICI', 'Vici Properties', 'Finance'), (486, 'VLO', 'Valero Energy', 'Energy'),
    (487, 'VLTO', 'Veralto', 'Indust'), (488, 'VMC', 'Vulcan Materials Company', 'Indust'), (489, 'VRSK', 'Verisk Analytics', 'Indust'),
    (490, 'VRSN', 'Verisign', 'Tech'), (491, 'VRT', 'Vertiv', 'Indust'), (492, 'VST', 'Vistra Corp.', 'Energy'),
    (493, 'VTR', 'Ventas', 'Finance'), (494, 'VTRS', 'Viatris', 'Health'), (495, 'WAB', 'Wabtec', 'Indust'),
    (496, 'WAT', 'Waters Corporation', 'Health'), (497, 'WBD', 'Warner Bros. Discovery', 'Comm'), (498, 'WDAY', 'Workday, Inc.', 'Tech'),
    (499, 'WDC', 'Western Digital', 'Tech'), (500, 'WEC', 'WEC Energy Group', 'Energy'), (501, 'WELL', 'Welltower', 'Finance'),
    (502, 'WM', 'Waste Management', 'Indust'), (503, 'WMB', 'Williams Companies', 'Energy'), (504, 'WRB', 'W. R. Berkley Corporation', 'Finance'),
    (505, 'WSM', 'Williams-Sonoma, Inc.', 'Consumer'), (506, 'WST', 'West Pharmaceutical Services', 'Health'), (507, 'WTW', 'Willis Towers Watson', 'Finance'),
    (508, 'WY', 'Weyerhaeuser', 'Finance'), (509, 'WYNN', 'Wynn Resorts', 'Consumer'), (510, 'XEL', 'Xcel Energy', 'Energy'),
    (511, 'XYL', 'Xylem Inc.', 'Indust'), (512, 'YUM', 'Yum! Brands', 'Consumer'), (513, 'ZBH', 'Zimmer Biomet', 'Health'),
    (514, 'ZBRA', 'Zebra Technologies', 'Tech'), (515, 'ZTS', 'Zoetis', 'Health'),
    # --- 516+: FERC-jurisdictional utilities outside the S&P 500 -----------------------
    # Added 2026-07-19. These are NOT index constituents; they are here because they are
    # FERC Form 1 / MBR filers with material generation that the FERC pipeline surfaces,
    # and a regulatory record for a company absent from the universe is unreachable in the
    # UI. Each was verified before inclusion to have a live yfinance quote, an SEC CIK,
    # populated company facts, and 40 recent filings -- so every existing feature works for
    # them, not just FERC.
    #
    # Deliberately excluded after checking: ALE (Allete -- taken private in 2025, yfinance
    # returns no data), and the foreign-parented utilities Tampa Electric (Emera), Tucson
    # Electric (Fortis) and National Grid Generation, whose parents file 40-F/20-F rather
    # than the 10-K/10-Q shapes the SEC overlay parses.
    (516, 'OGE', 'OGE Energy', 'Energy'), (517, 'POR', 'Portland General Electric', 'Energy'),
    (518, 'IDA', 'IDACORP', 'Energy'), (519, 'MGEE', 'MGE Energy', 'Energy'),
    (520, 'AVA', 'Avista Corp', 'Energy'), (521, 'BKH', 'Black Hills Corp', 'Energy'),
    (522, 'NWE', 'NorthWestern Energy', 'Energy'), (523, 'OTTR', 'Otter Tail Corp', 'Energy'),
    (524, 'TLN', 'Talen Energy', 'Energy'),
]

TICKERS = [row[1] for row in UNIVERSE]

# World markets: display name -> yfinance symbol
WORLD_INDICES = [
    ('S&P 500', '^GSPC'), ('Dow Jones', '^DJI'), ('Nasdaq Comp', '^IXIC'), ('Russell 2000', '^RUT'),
    ('VIX', '^VIX'), ('FTSE 100', '^FTSE'), ('DAX', '^GDAXI'), ('CAC 40', '^FCHI'),
    ('Nikkei 225', '^N225'), ('Hang Seng', '^HSI'), ('Shanghai Comp', '000001.SS'), ('ASX 200', '^AXJO'),
]
WORLD_FX = [
    ('EUR/USD', 'EURUSD=X'), ('GBP/USD', 'GBPUSD=X'), ('USD/JPY', 'USDJPY=X'), ('USD/CHF', 'USDCHF=X'),
    ('AUD/USD', 'AUDUSD=X'), ('USD/CAD', 'USDCAD=X'), ('USD/CNH', 'USDCNH=X'), ('NZD/USD', 'NZDUSD=X'),
]
WORLD_COMMODITIES = [
    ('WTI Crude', 'CL=F'), ('Brent Crude', 'BZ=F'), ('Gold', 'GC=F'),
    ('Silver', 'SI=F'), ('Nat Gas', 'NG=F'), ('Copper', 'HG=F'),
]
WORLD_CRYPTO = [
    ('BTC-USD', 'BTC-USD'), ('ETH-USD', 'ETH-USD'), ('SOL-USD', 'SOL-USD'),
    ('XRP-USD', 'XRP-USD'), ('DOGE-USD', 'DOGE-USD'), ('BNB-USD', 'BNB-USD'),
]

# Treasury yield tickers available via yfinance (tenor -> symbol)
YIELD_YF_TICKERS = {'3M': '^IRX', '5Y': '^FVX', '10Y': '^TNX', '30Y': '^TYX'}

# Remaining tenors sourced from FRED's public no-key CSV endpoint
FRED_YIELD_SERIES = {'1M': 'DGS1MO', '6M': 'DGS6MO', '1Y': 'DGS1', '2Y': 'DGS2', '20Y': 'DGS20'}

YIELD_TENOR_ORDER = ['1M', '3M', '6M', '1Y', '2Y', '5Y', '10Y', '20Y', '30Y']

# Macro tiles sourced from FRED (label -> (series_id, suffix, decimals))
FRED_MACRO_SERIES = {
    'FED FUNDS': ('DFF', '%', 2),
    'PCE INFL': ('PCEPI', '%', 1),   # displayed as YoY % change, computed from series
    'UNEMPLOY': ('UNRATE', '%', 1),
    'GDP Q/Q': ('A191RL1Q225SBEA', '%', 1),
}

DXY_YF_TICKER = 'DX-Y.NYB'
VIX_YF_TICKER = '^VIX'

# Frontend period -> (yfinance period, yfinance interval)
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

# Refresh intervals (seconds)
# QUOTES_REFRESH_SEC is the sleep *between* cycles, not the cycle period -- a full bulk
# download over the ~515-ticker universe takes ~60-70s on its own (measured), so the
# effective sweep cadence is closer to ~90-100s.
#
# Live prices no longer come from here: the tick stream (server/stream_client.py) carries
# price and day-change, so this sweep is now only responsible for volume, previous close,
# and covering symbols/hours the stream doesn't. That lets it run far less often, which
# is the point -- HTTP polling is what gets us rate-limited by Yahoo (the symptom being
# N/A prices), and the stream costs zero HTTP requests.
QUOTES_REFRESH_SEC = 120

# Hard cap on a single sweep, so a wedged fetch can't block every future refresh. Must
# stay comfortably above the 60-70s a healthy sweep costs -- see refresh_quotes().
QUOTES_TIMEOUT_SEC = 180

# Parallelism for the per-ticker sweeps (fundamentals, earnings, ticker news), each of
# which is one HTTP call per ticker across the whole universe. Sequentially that measures
# ~1.4s/ticker -- 12 minutes a sweep, which is why those columns sat on N/A.
#
# Kept deliberately modest. Yahoo rate-limits per client and it does not take much: at 8
# concurrent, a sweep gets ~75% of the way through the universe and then every remaining
# ticker comes back 429. The aim is a sweep that finishes inside its own refresh interval,
# not one that fetches as hard as possible. When we are throttled anyway, the sweep waits
# out RATE_LIMIT_COOLDOWN_SEC and retries rather than caching the miss.
FETCH_CONCURRENCY = 3
FETCH_MAX_RETRIES = 4
RATE_LIMIT_COOLDOWN_SEC = 30
WORLD_REFRESH_SEC = 15
FUNDAMENTALS_REFRESH_SEC = 30 * 60
EARNINGS_REFRESH_SEC = 24 * 60 * 60
ECON_REFRESH_SEC = 60 * 60

HISTORY_CACHE_TTL_SEC = 60

# Live tick stream (server/stream_client.py)
# Yahoo's streamer caps a single connection at ~100 symbols -- past that it silently drops
# the overflow rather than erroring -- so the universe is split across several connections.
# 90 leaves headroom under that cap and gives full coverage of the 515-ticker universe.
STREAM_ENABLED = True
STREAM_SHARD_SIZE = 90
STREAM_RECONNECT_MAX_SEC = 60

# How often ticks are flushed to connected browsers, coalesced into a single frame. The
# universe produces 200+ ticks/sec during regular hours; pushing each one individually
# would be thousands of frames/sec for no visible gain. 250ms (4Hz) reads as continuous.
STREAM_PUSH_MS = 250

# SEC EDGAR (server/sec_client.py)
# As-filed fundamentals, earnings actuals, filings, and Form 4 insider activity. SEC data
# changes on a quarterly/daily cadence, not per-second, so one daily sweep covers the whole
# universe -- it reuses the same bounded _sweep() as the yfinance fundamentals loop.
#
# SEC_USER_AGENT is not cosmetic: data.sec.gov returns 403 without a User-Agent that
# identifies the caller with a contact email. MUST be set to a real address before deploy.
# No API key is needed and the endpoint caps clients at ~10 req/sec (FETCH_CONCURRENCY=3 is
# well under it). The data is US-Government-Work public domain -- freely redistributable.
SEC_ENABLED = True
SEC_USER_AGENT = "ZLCG Terminal zlinecapital@gmail.com"
SEC_REFRESH_SEC = 24 * 60 * 60   # daily; as-filed facts only change when a 10-Q/10-K drops
SEC_INSIDER_MAX = 15             # most-recent Form 4 filings parsed on demand per company

# FERC (server/ferc_store.py, server/ferc_client.py)
# api.data.ferc.gov is a bulk dataset catalog, NOT a document/eLibrary API: four endpoints
# over ~41 curated datasets (entity registry, market-based rate database, Form 556, annual
# charges). See docs/ferc-api-reference.txt.
#
# Two properties of that API drive the design:
#   * No filtering or pagination -- "no ability to return a filtered subset" -- so every
#     pull is a FULL dataset and change detection is a row-hash diff, not a cursor.
#   * Dataset IDs change over time, so they are resolved by NAME from /data-assets/ on
#     every run. A hardcoded id would silently load a different dataset.
#
# Verified against the live API 2026-07-19 with a real key, so this is now on. The loops
# still no-op safely without FERC_API_KEY set -- main.py checks ferc_client.available()
# before starting them, and the router returns empty rather than erroring.
FERC_ENABLED = True
FERC_API_BASE = "https://api.data.ferc.gov/v1"
FERC_REFRESH_SEC = 24 * 60 * 60   # registries and annual filings, not tick data
FERC_MAX_DATASET_ROWS = 500_000   # /details/ guard: the API cannot page, so an oversized
                                  # dataset must be refused rather than streamed
FERC_TIMEOUT_SEC = (10, 120)      # (connect, read) -- full-dataset pulls are large
# FERC's documented default is 1,000 requests/hour, rolling. The daily sweep uses ~3 per
# dataset (details + dictionary + data), so this is not a binding constraint.
FERC_RATE_LIMIT_PER_HOUR = 1000

EIA_ENABLED = True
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

PUC_ENABLED = True
PUC_REFRESH_SEC = 24 * 60 * 60
PUC_SYNC_LIMIT = 200
PUC_STATE_SOCRATA_CONFIGS: dict[str, dict] = {}

# LLM (server/llm.py) -- OpenRouter, OpenAI chat-completions shape.
#
# The API key is the one value NOT pinned here: it is read from OPENROUTER_API_KEY at call
# time. Everything else is a literal so behaviour and cost are reviewable in the diff
# rather than dependent on the environment.
#
# Free-tier caveat: OpenRouter meters ':free' models PER ACCOUNT, not per user -- 50
# requests/day with no credits, 1,000/day after a one-time $10 purchase, 20/min either
# way. Since the key lives server-side, that budget is shared by everyone using the
# terminal. Fine for a test product; revisit before any real multi-user launch.
LLM_ENABLED = True
# Verified live 2026-07-19. The previous pin, qwen/qwen3-235b-a22b:free, now 404s with
# "This model is unavailable for free" -- free slugs are withdrawn without notice, so treat
# this value as PERISHABLE. To re-pick: GET https://openrouter.ai/api/v1/models and filter
# for ids ending ':free' with 'tools' in supported_parameters (16 of 20 free models qualify
# today). A withdrawn model is not a silent failure -- the copilot returns COPILOT ERROR
# and llm.py logs the 404 body, which names the replacement slug.
#
# All four candidates were tested against the real copilot with real tool results:
#   meta-llama/llama-3.3-70b-instruct:free  -- 429 from its provider (Venice) every time
#   qwen/qwen3-next-80b-a3b-instruct:free   -- 429 likewise
#   openai/gpt-oss-20b:free                 -- calls tools correctly, but GARBLED A NUMBER
#                                              in user-facing output ("+ $ Jude? 0.14"
#                                              where a price change belonged). Unacceptable
#                                              in a terminal people read prices off.
#   nvidia/nemotron-3-super-120b-a12b:free  -- chosen. Clean prose, correct multi-tool
#                                              calls, and it reported missing quote data
#                                              honestly instead of inventing a price.
#
# Caveat on the choice: nemotron is a reasoning model and emitted chain-of-thought into
# `content` on a bare prompt with no tools/system message. It did not do so through the
# copilot path, where the system prompt constrains it -- but if raw reasoning ever shows up
# in the UI, that is the cause, and gpt-oss-20b is the fallback to try.
LLM_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"
# Automatic failover target. When LLM_MODEL returns HTTP 404 -- the shape a withdrawn
# ':free' slug takes -- llm.run_tools retries the same round on this slug and then sticks
# with it for the rest of the loop (see llm._model_chain). gpt-oss-20b calls tools
# correctly; its known flaw is garbling a number in prose (see the LLM_MODEL notes above),
# which is why it is the fallback and not the default, but a garbled answer beats a
# COPILOT ERROR when the primary has vanished. Set to "" to disable failover.
LLM_MODEL_FALLBACK = "openai/gpt-oss-20b:free"
LLM_MAX_TOKENS = 4000                     # the old Anthropic path asked for 16000 and
                                          # never came close; answers are terse by design
LLM_TIMEOUT_SEC = (10, 60)                # (connect, read) -- a tool round-trip is slow
LLM_MAX_TOOL_ROUNDS = 6                   # bounds the agent loop; see llm.run_tools
LLM_APP_URL = "https://github.com/zlinecapital/zlcg"   # OpenRouter HTTP-Referer header
LLM_APP_TITLE = "ZLCG Terminal"                        # OpenRouter X-Title header
# Server-side backstop on how many prior conversation messages the AI tab may replay for
# multi-turn context. The frontend trims already; this caps a hand-crafted request so a
# client cannot grow one prompt unbounded. 20 messages ~= the last 10 Q&A exchanges.
COPILOT_HISTORY_MAX_MSGS = 20

# Daily request ceiling, enforced by server/llm_budget.py. This is OUR OWN count of
# outbound attempts, not something OpenRouter reports -- they publish no remaining-quota
# header. See the module docstring for why that approximation is acceptable.
#
# 50 is the uncredited free-tier allowance. A one-time $10 purchase raises it to 1,000,
# which is the only number that changes when this moves to production; the tool roster,
# prompt and safety machinery are identical at either tier. Each tester supplies their
# own OPENROUTER_API_KEY, so this ceiling is per-deployment, not shared across testers.
LLM_DAILY_REQUEST_BUDGET = 50
# Decline a NEW question once fewer than this many requests remain. A question may spend
# up to LLM_MAX_TOOL_ROUNDS, so stopping at zero would mean routinely starting loops we
# cannot finish -- and an unfinished loop spends the requests and returns nothing.
LLM_DAILY_SOFT_STOP_HEADROOM = LLM_MAX_TOOL_ROUNDS

# Result caps for the copilot's tools. These are much tighter than the equivalent UI caps
# (NEWS_MAX_ITEMS=200, routers/ferc.py MAX_ROWS=200) for a structural reason: a tool result
# enters the model's context and is RE-SENT on every subsequent round of the agent loop
# (see llm.run_tools), whereas a UI payload is rendered once and scrolled. A 200-headline
# tool result would crowd out the actual question by round three.
NEWS_TOOL_MAX = 15              # headlines per get_news call
MOVERS_TOOL_MAX = 10            # biggest movers appended to the untagged wire
SEC_FILINGS_TOOL_MAX = 15       # recent filings per get_sec_detail(section='filings')
SEC_SUBSIDIARIES_TOOL_MAX = 40  # Ex-21 can run to hundreds of entries for a large holdco
FERC_ENTITIES_TOOL_MAX = 20     # a large holdco registers dozens of FERC entities
FERC_AFFILIATES_TOOL_MAX = 25   # 18 CFR 35.36 disclosures run to hundreds per filer
FERC_FLEET_TOOL_MAX = 25        # ordered by capacity, so the cap keeps the material plants
FERC_AUTHS_TOOL_MAX = 10
FERC_FORM1_TOOL_MAX = 10        # ten years of annual metrics

# --- Text-to-SQL gateway (server/ferc_sql.py) -------------------------------------------
# The objects a model-generated SELECT may read. Enforced by a SQLite authorizer, not by
# inspecting the SQL string. Deliberately excludes:
#   dataset_rows  -- raw JSON landing table; docs/SCHEMA.md calls it a fallback and not a
#                    query surface, and json_extract over a blob is where text-to-SQL breaks
#   datasets, ingest_state, schema_docs, schema_tables -- pipeline plumbing, not data
# Adding a curated table here also means documenting it in schema_tables, or the model will
# not know it exists. See docs/RUNBOOK.md.
FERC_SQL_ALLOWED_OBJECTS = frozenset({
    "ferc_entities", "entity_affiliates", "mbr_authorizations", "gen_assets", "form1_facts",
    "v_company", "v_affiliates", "v_gen_fleet", "v_form1_annual",
})
# Tighter than the panel's 200: these rows enter the model's context and are re-sent on
# every subsequent round of the agent loop.
FERC_SQL_MAX_ROWS = 50
# Wall-clock bound enforced by a progress handler. Generous for a 50-row capped local read
# with no network; tight enough that an unjoined cross product (entity_affiliates x
# gen_assets is ~120M rows) cannot wedge a worker thread.
FERC_SQL_TIMEOUT_SEC = 3.0

# --- Documentation search (server/docs_index.py) ----------------------------------------
# Kept deliberately small. Doc sections are prose, and prose is the heaviest thing that can
# enter the context -- three sections at 1,200 chars is ~900 tokens, re-sent on every
# subsequent round of the agent loop.
DOCS_TOOL_MAX_SECTIONS = 3
DOCS_TOOL_MAX_CHARS = 1200

# --- RAG / embeddings (server/embeddings.py, rag_store.py, rag_index.py) -----------------
# Semantic retrieval over the doc corpus (docs/*) and, on demand, SEC filing text. This is
# an OVERLAY on the keyword search above, not a replacement: when EMBEDDINGS_ENABLED is off
# or no key is present, rag_index.search falls back to docs_index.search, so the copilot
# degrades to keyword matching rather than losing the tool. Same in-band-degrade contract
# the rest of the system keeps.
#
# The key is NOT pinned here (same rule as OPENROUTER_API_KEY): embeddings.key() reads
# EMBEDDINGS_API_KEY, falling back to OPENAI_API_KEY, at call time.
#
# Provider is Voyage AI. Chosen over OpenAI/Gemini for the free tier: Voyage grants a large
# ONE-TIME token allotment rather than a daily-reset quota, so there is no per-day 429 wall
# and none of the "free-tier quota stuck at 0" metering failures reported against Gemini's
# embeddings free tier in late 2025. The corpus here is tiny (the whole doc set is one batch,
# SEC filings embed one ticker at a time), so that grant lasts effectively forever.
#
# Voyage's endpoint is OpenAI-shaped (model + input list -> data[].embedding sorted by
# index), so embeddings.py speaks to it unchanged; switching providers is just these two URLs
# and the model name. To use the finance-domain model instead, set EMBEDDINGS_MODEL to
# "voyage-finance-2" -- tuned on filings/earnings text, a natural fit for the SEC corpus.
EMBEDDINGS_ENABLED = True
EMBEDDINGS_API_URL = "https://api.voyageai.com/v1/embeddings"
# voyage-3.5-lite: 1024-d, fast, and on the most generous free grant. The model id is stored
# on every cached row (rag_store.chunk.model), so changing this value invalidates old vectors
# cleanly -- they are ignored on read and re-embedded on the next build, never mixed.
EMBEDDINGS_MODEL = "voyage-3.5-lite"
# Voyage improves retrieval with an input_type of "query" vs "document" (asymmetric
# embeddings). embeddings.py sends it when this is True; set False for a provider that rejects
# the field (OpenAI's endpoint 400s on an unknown parameter).
EMBEDDINGS_INPUT_TYPE = True
# Inputs per request. Kept small on purpose: Voyage's free tier WITHOUT a payment method is
# throttled to 10K tokens/minute, and a single request over that budget 429s outright. At
# ~375 tokens for a full-size chunk, 16 keeps a request near ~6K tokens, comfortably under the
# per-request ceiling; the cross-request throttle is handled by the 429 backoff below. Adding
# a payment method unlocks Voyage's standard limits (much higher), at which point this and the
# retry settings barely matter -- raise EMBEDDINGS_BATCH to make builds instant.
EMBEDDINGS_BATCH = 16
# 429 backoff for the INDEXING path only (build_docs / ensure_ticker_filings). A live query
# never waits -- it drops to keyword search. 25s ~ one free-tier request slot (3 RPM); six
# retries covers a multi-batch corpus build across the per-minute token window.
EMBEDDINGS_RATELIMIT_SLEEP_SEC = 25
EMBEDDINGS_RATELIMIT_MAX_RETRIES = 6
RAG_TOP_K = 3                  # sections returned per search; matches DOCS_TOOL_MAX_SECTIONS
RAG_CHUNK_CHARS = 1500         # target size of a SEC filing chunk, split on paragraph breaks
# Cosine floor below which a match is treated as no match, so search can return "nothing
# found" rather than the least-irrelevant section (the keyword fallback gets this for free --
# a zero term-hit scores out). The right value is MODEL-DEPENDENT: Voyage embeddings are not
# zero-centred, so unrelated pairs sit higher than OpenAI's ~0.1-0.25. 0.4 is a conservative
# start for voyage-3.5-lite; tune against real scores once the first questions are logged.
RAG_MIN_SCORE = 0.40
# Cap the number of chunks one company's filings may contribute. A 10-K runs to hundreds of
# pages; without a cap a single ticker could dominate rag.db and the model's context.
SEC_RAG_MAX_CHUNKS_PER_TICKER = 60
# Filing text is cached RAW (fetched + chunked once, no embedding cost) and embedded LAZILY at
# query time: a cheap keyword pre-filter narrows a filing's chunks to this many candidates, and
# only those get embedded before the cosine rank. This is what keeps search_filings inside a
# free embeddings tier's per-request token budget -- embedding ~8 relevant chunks per question
# instead of an entire 10-K up front. Vectors are persisted, so overlapping questions reuse them.
RAG_SEC_PREFILTER_K = 8
# Which filing forms get embedded for search_filings. The narrative disclosure lives in the
# annual/quarterly reports; 8-Ks and ownership forms are handled by other tools.
SEC_RAG_FORMS = ("10-K", "10-Q")

# News + alerts
# NEWS_REFRESH_SEC: a full per-ticker yfinance news sweep over ~515 tickers takes
# ~4min on its own (measured ~0.48s/ticker sequential), so this is set well above that.
NEWS_REFRESH_SEC = 10 * 60
WIRE_REFRESH_SEC = 5 * 60      # broad market RSS wire -- a handful of feeds, fast
NEWS_MAX_ITEMS = 200           # cap on merged/deduped feed returned per request
ALERT_THRESHOLD_PCT = 3.0      # |day chg%| that surfaces a ticker as a price-move alert

# Broad market wire -- free, no-key RSS feeds (verified live, standard RSS 2.0 structure)
WIRE_FEEDS = [
    ('Yahoo Finance', 'https://finance.yahoo.com/news/rssindex'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    ('CNBC', 'https://www.cnbc.com/id/100003114/device/rss/rss.html'),
    ('Investing.com', 'https://www.investing.com/rss/news_25.rss'),
    ('Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml'),
]
