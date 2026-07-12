"""Static configuration: ticker universe, period mapping, FRED series, refresh intervals.

The 100-company universe (rank, symbol, name, sector) is moved here from index.html's
old RAW_UNIVERSE array -- sector/rank aren't standardized fields yfinance exposes
reliably for all names, so we keep our own mapping and merge in live data by ticker.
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
    (100, 'PSA', 'Public Storage', 'Finance'),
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

# Free public RSS feeds (no API key). Any single feed dying just thins the wire,
# handled per-feed in news_client.fetch_headlines.
NEWS_RSS_FEEDS = [
    ('Yahoo Finance', 'https://finance.yahoo.com/news/rssindex'),
    ('CNBC Markets', 'https://www.cnbc.com/id/20910258/device/rss/rss.html'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
]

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
QUOTES_REFRESH_SEC = 15
WORLD_REFRESH_SEC = 15
FUNDAMENTALS_REFRESH_SEC = 30 * 60
EARNINGS_REFRESH_SEC = 24 * 60 * 60
ECON_REFRESH_SEC = 60 * 60
NEWS_REFRESH_SEC = 5 * 60

HISTORY_CACHE_TTL_SEC = 60
