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
    (516, 'OGE', 'OGE Energy', 'Energy'), (517, 'POR', 'Portland General Electric', 'Energy'),
    (518, 'IDA', 'IDACORP', 'Energy'), (519, 'MGEE', 'MGE Energy', 'Energy'),
    (520, 'AVA', 'Avista Corp', 'Energy'), (521, 'BKH', 'Black Hills Corp', 'Energy'),
    (522, 'NWE', 'NorthWestern Energy', 'Energy'), (523, 'OTTR', 'Otter Tail Corp', 'Energy'),
    (524, 'TLN', 'Talen Energy', 'Energy'),
]

TICKERS = [row[1] for row in UNIVERSE]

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
QUOTES_TIMEOUT_SEC = 180

FETCH_CONCURRENCY = 3
FETCH_MAX_RETRIES = 4
RATE_LIMIT_COOLDOWN_SEC = 30
WORLD_REFRESH_SEC = 15
FUNDAMENTALS_REFRESH_SEC = 30 * 60
EARNINGS_REFRESH_SEC = 24 * 60 * 60
ECON_REFRESH_SEC = 60 * 60

HISTORY_CACHE_TTL_SEC = 60

STREAM_ENABLED = True
STREAM_SHARD_SIZE = 90
STREAM_RECONNECT_MAX_SEC = 60

STREAM_PUSH_MS = 250

SEC_ENABLED = True
SEC_USER_AGENT = "ZLCG Terminal zlinecapital@gmail.com"
SEC_REFRESH_SEC = 24 * 60 * 60
SEC_INSIDER_MAX = 15

FERC_ENABLED = True
FERC_API_BASE = "https://api.data.ferc.gov/v1"
FERC_REFRESH_SEC = 24 * 60 * 60
FERC_MAX_DATASET_ROWS = 500_000
FERC_TIMEOUT_SEC = (10, 120)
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

LLM_ENABLED = True
LLM_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"
LLM_MODEL_FALLBACK = "openai/gpt-oss-20b:free"
LLM_MAX_TOKENS = 4000
LLM_TIMEOUT_SEC = (10, 60)
LLM_MAX_TOOL_ROUNDS = 6
LLM_APP_URL = "https://github.com/zlinecapital/zlcg"
LLM_APP_TITLE = "ZLCG Terminal"
COPILOT_HISTORY_MAX_MSGS = 20

LLM_DAILY_REQUEST_BUDGET = 50
LLM_DAILY_SOFT_STOP_HEADROOM = LLM_MAX_TOOL_ROUNDS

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

EMBEDDINGS_ENABLED = True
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

# Modeling copilot (server/modeling/, server/routers/model_copilot.py)
# Uploads are parsed in memory and never written to disk, so the caps below are the only
# thing bounding what one request can allocate.
MODELING_ENABLED = True
MODELING_UPLOAD_MAX_BYTES = 2 * 1024 * 1024
MODELING_UPLOAD_EXTS = frozenset({".xlsx", ".csv"})
MODELING_UPLOAD_MAX_ROWS = 400
MODELING_UPLOAD_MAX_COLS = 24
MODELING_MAX_PERIODS = 12
MODELING_MAX_ROWS_PER_SECTION = 40
MODELING_MAX_FORECAST_PERIODS = 10
# Workbooks and parsed uploads live in a process-local dict (server/modeling/store.py).
# A restart drops them, which is correct: neither is a record, only a handoff buffer.
MODELING_UPLOAD_TTL_SEC = 60 * 60
MODELING_WORKBOOK_TTL_SEC = 30 * 60
MODELING_STORE_MAX_ENTRIES = 32
MODELING_HISTORY_MAX_MSGS = COPILOT_HISTORY_MAX_MSGS

# Built React client (server/spa.py). Produced by `npm run build:static` in zentinel-ai/;
# absent in a dev checkout, where Vite serves the frontend and proxies the API here instead.
SPA_CLIENT_DIR = "zentinel-ai/dist/client"
SPA_SHELL_NAME = "_shell.html"

# Marks the session cookie Secure, so the browser withholds it from plain HTTP. Off by
# default because dev runs on http://127.0.0.1 and a Secure cookie there would silently
# never come back. **Set it True for any deployment behind TLS** -- see RUNBOOK §9.
SESSION_COOKIE_SECURE = False

NEWS_REFRESH_SEC = 10 * 60
WIRE_REFRESH_SEC = 5 * 60
NEWS_MAX_ITEMS = 200
ALERT_THRESHOLD_PCT = 3.0

WIRE_FEEDS = [
    ('Yahoo Finance', 'https://finance.yahoo.com/news/rssindex'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    ('CNBC', 'https://www.cnbc.com/id/100003114/device/rss/rss.html'),
    ('Investing.com', 'https://www.investing.com/rss/news_25.rss'),
    ('Federal Reserve', 'https://www.federalreserve.gov/feeds/press_all.xml'),
]
