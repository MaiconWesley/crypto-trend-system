"""
Crypto Trend System v3.0 - Múltiplas APIs + SQLite + Simulador de Carteira
"""
import os
import json
import time
import sqlite3
import logging
import threading
from datetime import datetime
from typing import Dict, List, Optional

import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, render_template, jsonify, request, redirect, url_for, session

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("crypto-trend-v3")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "crypto-trend-secret-key-change-in-production")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "crypto_trend.db")
CACHE_DIR = os.path.join(BASE_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

UPDATE_INTERVAL = 60

TREND_THRESHOLDS = {
    "price_change_24h_min": 1.0,
    "price_change_1h_min": 0.3,
    "min_volume_usd": 500_000,
    "max_price_usd": 5.0,
    "rsi_oversold": 30,
    "rsi_overbought": 70,
}

# ===== PARÂMETROS DE OSCILAÇÃO / HYPE (análise profunda) =====
HYPE_THRESHOLDS = {
    "hype_change_24h_min": 10.0,      # >= +10% em 24h já chama atenção (hype)
    "hype_change_1h_min": 3.0,        # >= +3% em 1h = movimento forte e recente
    "rsi_overextended": 75,           # RSI acima de 75 = sobrecomprado extremo
    "distance_from_high_max": 5.0,    # a menos de 5% da máxima de 24h = topo próximo
    "trend_hours_late": 6,            # mais de 6h em tendência de alta = hype avançado
    "oscillation_high": 8.0,          # oscilação (high-low) acima de 8% = muito volátil
    "volume_strong_multiplier": 1.5,  # volume >= 1.5x a média = interesse forte
}

# Opções de ordenação do scanner
SORT_OPTIONS = {
    "strength": "Força do sinal (compra/venda mais forte)",
    "change_24h": "Variação 24h (maiores primeiro)",
    "volume": "Volume 24h (maiores primeiro)",
    "price": "Preço (menores primeiro)",
}

MAX_WORKERS = 6

# ==================== BANCO DE DADOS SQLITE ====================

def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS portfolio (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            name TEXT,
            amount REAL NOT NULL DEFAULT 0,
            buy_price REAL NOT NULL DEFAULT 0,
            buy_date TEXT,
            notes TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            price REAL NOT NULL,
            recorded_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS signals_cache (
            symbol TEXT PRIMARY KEY,
            signal TEXT,
            strength TEXT,
            score REAL,
            rsi REAL,
            change_24h REAL,
            change_1h REAL,
            price REAL,
            updated_at TEXT
        )
    """)
    conn.commit()
    conn.close()
    logger.info("Banco SQLite inicializado: %s", DB_PATH)

def migrate_db():
    """Adiciona colunas novas ao signals_cache sem destruir dados existentes."""
    conn = get_db()
    c = conn.cursor()
    migrations = [
        "ALTER TABLE signals_cache ADD COLUMN high_24h REAL",
        "ALTER TABLE signals_cache ADD COLUMN low_24h REAL",
        "ALTER TABLE signals_cache ADD COLUMN oscillation_pct REAL",
        "ALTER TABLE signals_cache ADD COLUMN distance_from_high_pct REAL",
        "ALTER TABLE signals_cache ADD COLUMN volume_ratio REAL",
        "ALTER TABLE signals_cache ADD COLUMN hype_stage TEXT",
        "ALTER TABLE signals_cache ADD COLUMN hype_message TEXT",
        "ALTER TABLE signals_cache ADD COLUMN hype_warning INTEGER",
        "ALTER TABLE signals_cache ADD COLUMN trend_hours INTEGER",
        "ALTER TABLE signals_cache ADD COLUMN source TEXT",
        "ALTER TABLE signals_cache ADD COLUMN is_trending INTEGER",
    ]
    for sql in migrations:
        try:
            c.execute(sql)
        except sqlite3.OperationalError:
            pass  # coluna já existe
    conn.commit()
    conn.close()
    logger.info("Migração do banco verificada/concluída")

init_db()
migrate_db()

# ==================== COLETORES DE API ====================

class ExchangeCollector:
    def __init__(self, name: str, timeout: int = 15):
        self.name = name
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})

    def _safe_get(self, url: str, params: dict = None) -> Optional[dict]:
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.warning("[%s] Erro %s: %s", self.name, url, e)
            return None

class BinanceCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("Binance")
        self.base_url = "https://api.binance.com/api/v3"

    def fetch_tickers(self) -> List[Dict]:
        data = self._safe_get(f"{self.base_url}/ticker/24hr")
        return data or []

    def fetch_klines(self, symbol: str, interval: str = "1h", limit: int = 24) -> List[List]:
        data = self._safe_get(
            f"{self.base_url}/klines",
            params={"symbol": symbol, "interval": interval, "limit": limit},
        )
        return data or []

class CoinGeckoCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("CoinGecko")
        self.base_url = "https://api.coingecko.com/api/v3"

    def fetch_markets(self) -> List[Dict]:
        params = {
            "vs_currency": "usd",
            "order": "volume_desc",
            "per_page": 100,
            "page": 1,
            "sparkline": "false",
            "price_change_percentage": "24h,1h",
        }
        data = self._safe_get(f"{self.base_url}/coins/markets", params=params)
        return data or []

class KrakenCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("Kraken")
        self.base_url = "https://api.kraken.com/0/public"

    def fetch_tickers(self) -> List[Dict]:
        pairs_data = self._safe_get(f"{self.base_url}/AssetPairs")
        if not pairs_data:
            return []
        pairs = [p for p in pairs_data.get("result", {}) if p.endswith(("USDT", "USD", "XBT"))]
        results = []
        for i in range(0, min(len(pairs), 30), 15):
            batch = pairs[i:i+15]
            ticker_data = self._safe_get(f"{self.base_url}/Ticker", params={"pair": ",".join(batch)})
            if not ticker_data:
                continue
            for pair_name, info in ticker_data.get("result", {}).items():
                try:
                    price = float(info.get("c", [0])[0])
                    volume = float(info.get("v", [0, 0])[1])
                    symbol = pair_name.replace("USDT", "/USDT").replace("USD", "/USD").replace("XBT", "/BTC")
                    results.append({
                        "symbol": symbol,
                        "price": price,
                        "change_24h_pct": 0.0,
                        "volume_24h": volume,
                        "quote_volume_24h": price * volume,
                        "source": "Kraken API",
                    })
                except Exception:
                    continue
            time.sleep(0.4)
        return results

class OKXCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("OKX")
        self.base_url = "https://www.okx.com/api/v5"

    def fetch_tickers(self) -> List[Dict]:
        data = self._safe_get(f"{self.base_url}/market/tickers", params={"instType": "SPOT"})
        if not data:
            return []
        results = []
        for item in data.get("data", []):
            try:
                inst_id = item.get("instId", "")
                if not inst_id.endswith(("-USDT", "-USD", "-BTC")):
                    continue
                price = float(item.get("last", 0))
                change_pct = float(item.get("chg24h", 0)) * 100
                volume = float(item.get("vol24h", 0))
                quote_volume = float(item.get("volCcy24h", 0))
                symbol = inst_id.replace("-", "/")
                results.append({
                    "symbol": symbol,
                    "price": price,
                    "change_24h_pct": change_pct,
                    "volume_24h": volume,
                    "quote_volume_24h": quote_volume,
                    "source": "OKX API",
                })
            except Exception:
                continue
        return results


class CoingeckoTrendingCollector(ExchangeCollector):
    """CoinGecko /search/trending - lista moedas em alta/hype em tempo real.
    Útil para detectar quais criptos estão no 'top 7 de trending' e ajustar
    a análise de hype/exaustão."""
    def __init__(self):
        super().__init__("CoinGecko-Trending")
        self.base_url = "https://api.coingecko.com/api/v3"

    def fetch_trending(self) -> List[Dict]:
        data = self._safe_get(f"{self.base_url}/search/trending")
        if not data:
            return []
        results = []
        for item in data.get("coins", []):
            try:
                coin = item.get("item", {})
                symbol = coin.get("symbol", "").upper()
                name = coin.get("name", "")
                market_cap_rank = coin.get("market_cap_rank")
                price_btc = coin.get("price_btc")
                slug = coin.get("id", "")
                results.append({
                    "symbol": symbol,
                    "name": name,
                    "slug": slug,
                    "market_cap_rank": market_cap_rank,
                    "price_btc": price_btc,
                    "trending": True,
                    "source": "CoinGecko Trending",
                })
            except Exception:
                continue
        return results


class KuCoinCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("KuCoin")
        self.base_url = "https://api.kucoin.com/api/v1"

    def fetch_tickers(self) -> List[Dict]:
        data = self._safe_get(f"{self.base_url}/market/allTickers")
        if not data:
            return []
        results = []
        for item in data.get("data", {}).get("ticker", []):
            try:
                symbol = item.get("symbol", "")
                if not symbol.endswith("-USDT"):
                    continue
                price = float(item.get("last", 0) or 0)
                change_pct = float(item.get("changeRate", 0) or 0) * 100
                high = float(item.get("high", 0) or 0)
                low = float(item.get("low", 0) or 0)
                volume = float(item.get("vol", 0) or 0)
                quote_volume = float(item.get("turnover", 0) or 0)
                if price <= 0 or quote_volume < TREND_THRESHOLDS["min_volume_usd"]:
                    continue
                oscillation = round(((high - low) / low) * 100, 2) if low > 0 else None
                results.append({
                    "symbol": symbol.replace("-USDT", "/USDT"),
                    "price": price,
                    "change_24h_pct": round(change_pct, 2),
                    "high_24h": round(high, 8),
                    "low_24h": round(low, 8),
                    "oscillation_pct": oscillation,
                    "volume_24h": round(volume, 2),
                    "quote_volume_24h": round(quote_volume, 2),
                    "source": "KuCoin API",
                })
            except Exception:
                continue
        return results


class BybitCollector(ExchangeCollector):
    def __init__(self):
        super().__init__("Bybit")
        self.base_url = "https://api.bybit.com/v5/market"

    def fetch_tickers(self) -> List[Dict]:
        data = self._safe_get(f"{self.base_url}/tickers", params={"category": "spot"})
        if not data:
            return []
        results = []
        for item in data.get("result", {}).get("list", []):
            try:
                symbol = item.get("symbol", "")
                if not symbol.endswith("USDT"):
                    continue
                price = float(item.get("lastPrice", 0) or 0)
                change_pct = float(item.get("price24hPct", 0) or 0)
                high = float(item.get("high24hPrice", 0) or 0)
                low = float(item.get("low24hPrice", 0) or 0)
                volume = float(item.get("volume24h", 0) or 0)
                quote_volume = float(item.get("turnover24h", 0) or 0)
                if price <= 0 or quote_volume < TREND_THRESHOLDS["min_volume_usd"]:
                    continue
                oscillation = round(((high - low) / low) * 100, 2) if low > 0 else None
                results.append({
                    "symbol": symbol.replace("USDT", "/USDT"),
                    "price": price,
                    "change_24h_pct": round(change_pct, 2),
                    "high_24h": round(high, 8),
                    "low_24h": round(low, 8),
                    "oscillation_pct": oscillation,
                    "volume_24h": round(volume, 2),
                    "quote_volume_24h": round(quote_volume, 2),
                    "source": "Bybit API",
                })
            except Exception:
                continue
        return results


# ==================== INDICADORES ====================

class IndicatorAnalyzer:
    @staticmethod
    def calculate_rsi(prices: List[float], period: int = 14) -> Optional[float]:
        if len(prices) < period + 1:
            return None
        gains, losses = [], []
        for i in range(1, len(prices)):
            change = prices[i] - prices[i-1]
            gains.append(change if change > 0 else 0)
            losses.append(abs(change) if change < 0 else 0)
        avg_gain = sum(gains[-period:]) / period
        avg_loss = sum(losses[-period:]) / period
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return round(100 - (100 / (1 + rs)), 2)

    @staticmethod
    def calculate_momentum(prices: List[float]) -> Optional[float]:
        if len(prices) < 2:
            return None
        return round(((prices[-1] - prices[0]) / prices[0]) * 100, 2)

    @staticmethod
    def get_signal(rsi, change_24h, change_1h, volume_ratio, momentum) -> Dict:
        reasons = []
        score = 0
        if rsi is not None:
            if rsi < TREND_THRESHOLDS["rsi_oversold"]:
                reasons.append(f"RSI sobrevendido ({rsi}) - oportunidade")
                score += 3
            elif rsi > TREND_THRESHOLDS["rsi_overbought"]:
                reasons.append(f"RSI sobrecomprado ({rsi}) - risco")
                score -= 3
            else:
                reasons.append(f"RSI neutro ({rsi})")
        if change_24h > 5:
            reasons.append(f"Alta forte 24h (+{change_24h:.2f}%)")
            score += 2
        elif change_24h > 2:
            reasons.append(f"Alta moderada 24h (+{change_24h:.2f}%)")
            score += 1
        elif change_24h < -5:
            reasons.append(f"Queda forte 24h ({change_24h:.2f}%)")
            score -= 2
        elif change_24h < -2:
            reasons.append(f"Queda moderada 24h ({change_24h:.2f}%)")
            score -= 1
        if change_1h > 1:
            reasons.append(f"Alta 1h (+{change_1h:.2f}%)")
            score += 2
        elif change_1h < -1:
            reasons.append(f"Queda 1h ({change_1h:.2f}%)")
            score -= 2
        if volume_ratio > 2:
            reasons.append("Volume alto - interesse elevado")
            score += 2
        elif volume_ratio > 1.5:
            reasons.append("Volume acima da média")
            score += 1
        if momentum is not None:
            if momentum > 5:
                reasons.append(f"Momentum positivo ({momentum:.2f}%)")
                score += 1
            elif momentum < -5:
                reasons.append(f"Momentum negativo ({momentum:.2f}%)")
                score -= 1
        if score >= 5:
            signal, strength, color = "COMPRA", "FORTE" if score >= 7 else "MODERADA", "#22c55e"
        elif score <= -5:
            signal, strength, color = "VENDA", "FORTE" if score <= -7 else "MODERADA", "#ef4444"
        elif score >= 1:
            signal, strength, color = "COMPRA", "FRACA", "#84cc16"
        elif score <= -1:
            signal, strength, color = "VENDA", "FRACA", "#f97316"
        else:
            signal, strength, color = "NEUTRO", "—", "#64748b"
        if not reasons:
            reasons = ["Dados insuficientes"]
        return {"signal": signal, "strength": strength, "reasons": reasons, "color": color, "score": score}

analyzer = IndicatorAnalyzer()

# ==================== AGREGADOR PRINCIPAL ====================

class CryptoAnalyzer:
    def __init__(self):
        self.collectors = [
            BinanceCollector(),
            CoinGeckoCollector(),
            OKXCollector(),
            KrakenCollector(),
            KuCoinCollector(),
            BybitCollector(),
            CoingeckoTrendingCollector(),
        ]
        self._cache = []
        self._cache_time = None

    def _process_binance_coin(self, item: Dict, max_price: float) -> Optional[Dict]:
        try:
            symbol = item.get("symbol", "")
            if not symbol.endswith("USDT"):
                return None
            price = float(item.get("lastPrice", 0))
            change_24h = float(item.get("priceChangePercent", 0))
            high_24h = float(item.get("highPrice", 0) or 0)
            low_24h = float(item.get("lowPrice", 0) or 0)
            volume = float(item.get("volume", 0) or 0)
            quote_volume = float(item.get("quoteVolume", 0) or 0)
            if price > max_price or price <= 0:
                return None
            if quote_volume < TREND_THRESHOLDS["min_volume_usd"]:
                return None
            klines = self.collectors[0].fetch_klines(symbol, "1h", 24)
            close_prices = [float(k[4]) for k in klines] if klines else []
            volumes = [float(k[5]) for k in klines] if klines else []
            avg_volume = (sum(volumes) / len(volumes)) if volumes else 0
            last_volume = volumes[-1] if volumes else volume
            volume_ratio = round((last_volume / avg_volume), 2) if avg_volume > 0 else 1.0
            rsi = IndicatorAnalyzer.calculate_rsi(close_prices) if close_prices else None
            momentum = IndicatorAnalyzer.calculate_momentum(close_prices) if close_prices else None
            change_1h = round(((close_prices[-1] - close_prices[-2]) / close_prices[-2]) * 100, 2) if len(close_prices) >= 2 else None
            signal = IndicatorAnalyzer.get_signal(
                rsi, change_24h, change_1h if change_1h else 0, volume_ratio, momentum
            )
            oscillation = round(((high_24h - low_24h) / low_24h) * 100, 2) if low_24h > 0 else None
            distance_from_high = round(((price - high_24h) / high_24h) * 100, 2) if high_24h > 0 else None
            return {
                "symbol": symbol.replace("USDT", "/USDT"), "base_symbol": symbol,
                "price": round(price, 8), "change_24h_pct": round(change_24h, 2),
                "change_1h_pct": change_1h, "volume_24h": round(volume, 2),
                "quote_volume_24h": round(quote_volume, 2), "rsi": rsi, "momentum": momentum,
                "high_24h": round(high_24h, 8), "low_24h": round(low_24h, 8),
                "oscillation_pct": oscillation,
                "distance_from_high_pct": distance_from_high,
                "volume_ratio": volume_ratio,
                "signal": signal["signal"], "strength": signal["strength"],
                "score": signal["score"],
                "signal_color": signal["color"], "signal_reasons": signal["reasons"],
                "source": "Binance API", "updated_at": datetime.now().isoformat(),
            }
        except Exception:
            return None

    @staticmethod
    def _simple_signal(change_24h, rsi=None) -> Dict:
        """Sinal simples para fontes que não têm indicadores de gráfico (KuCoin/Bybit)."""
        if change_24h is None:
            return {"signal": "NEUTRO", "strength": "—", "score": 0, "color": "#64748b",
                    "reasons": ["Sem indicadores suficientes"]}
        score = 0
        reasons = []
        if rsi is not None:
            if rsi < 30:
                score += 2
                reasons.append(f"RSI sobrevendido ({rsi})")
            elif rsi > 70:
                score -= 2
                reasons.append(f"RSI sobrecomprado ({rsi})")
        if change_24h > 5:
            score += 2
            reasons.append(f"Alta forte 24h (+{change_24h:.2f}%)")
        elif change_24h > 2:
            score += 1
            reasons.append(f"Alta moderada 24h (+{change_24h:.2f}%)")
        elif change_24h < -5:
            score -= 2
            reasons.append(f"Queda forte 24h ({change_24h:.2f}%)")
        elif change_24h < -2:
            score -= 1
            reasons.append(f"Queda moderada 24h ({change_24h:.2f}%)")
        if score >= 3:
            return {"signal": "COMPRA", "strength": "MODERADA", "score": score, "color": "#22c55e", "reasons": reasons}
        if score <= -3:
            return {"signal": "VENDA", "strength": "MODERADA", "score": score, "color": "#ef4444", "reasons": reasons}
        if score >= 1:
            return {"signal": "COMPRA", "strength": "FRACA", "score": score, "color": "#84cc16", "reasons": reasons}
        if score <= -1:
            return {"signal": "VENDA", "strength": "FRACA", "score": score, "color": "#f97316", "reasons": reasons}
        return {"signal": "NEUTRO", "strength": "—", "score": score, "color": "#64748b",
                "reasons": reasons or ["Sem sinal claro"]}

    def _fetch_trending_symbols(self) -> Dict[str, Dict]:
        """Busca a lista de moedas em trending no CoinGecko.
        Retorna um dict: {SYMBOL: {name, rank, slug, ...}} para marcar hype."""
        trending = {}
        try:
            data = self.collectors[6].fetch_trending()  # CoingeckoTrendingCollector
            for item in data:
                sym = item.get("symbol", "").upper()
                if sym:
                    trending[sym] = item
        except Exception as e:
            logger.warning("[Trending] Erro ao buscar trending: %s", e)
        return trending

    def fetch_and_analyze(self, max_price: float = 5.0, force: bool = False, sort: str = "strength") -> List[Dict]:
        now = datetime.now()
        if not force and self._cache and self._cache_time and (now - self._cache_time).seconds < UPDATE_INTERVAL:
            return self._cache

        # 0) CoinGecko Trending: moedas em hype em tempo real
        trending_map = self._fetch_trending_symbols()

        # 1) Binance: análise completa com indicadores (RSI, momentum, volume ratio)
        binance_results = []
        tickers = self.collectors[0].fetch_tickers()
        if tickers:
            candidates = []
            for item in tickers:
                try:
                    symbol = item.get("symbol", "")
                    if not symbol.endswith("USDT"):
                        continue
                    price = float(item.get("lastPrice", 0))
                    qv = float(item.get("quoteVolume", 0))
                    if price > max_price or price <= 0 or qv < TREND_THRESHOLDS["min_volume_usd"]:
                        continue
                    candidates.append(item)
                except Exception:
                    continue
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = {executor.submit(self._process_binance_coin, item, max_price): item for item in candidates}
                for future in as_completed(futures):
                    r = future.result()
                    if r:
                        binance_results.append(r)

        # 2) KuCoin e Bybit: dados complementares (sem indicadores de gráfico)
        extra_results = []
        known_symbols = {r["symbol"] for r in binance_results}

        def _collect_extra(collector):
            try:
                return collector.fetch_tickers() or []
            except Exception:
                return []

        with ThreadPoolExecutor(max_workers=2) as ex:
            futures = [ex.submit(_collect_extra, self.collectors[4]), ex.submit(_collect_extra, self.collectors[5])]
            for fut in as_completed(futures):
                for item in fut.result():
                    try:
                        sym = item.get("symbol", "")
                        price = float(item.get("price", 0) or 0)
                        qv = float(item.get("quote_volume_24h", 0) or 0)
                        chg = item.get("change_24h_pct")
                        if sym in known_symbols or price > max_price or price <= 0 or qv < TREND_THRESHOLDS["min_volume_usd"]:
                            continue
                        sig = self._simple_signal(chg)
                        extra_results.append({
                            "symbol": sym, "base_symbol": sym.replace("/", ""),
                            "price": round(price, 8),
                            "change_24h_pct": round(chg, 2) if chg is not None else None,
                            "change_1h_pct": None,
                            "volume_24h": item.get("volume_24h"),
                            "quote_volume_24h": round(qv, 2),
                            "rsi": None, "momentum": None,
                            "high_24h": item.get("high_24h"), "low_24h": item.get("low_24h"),
                            "oscillation_pct": item.get("oscillation_pct"),
                            "distance_from_high_pct": item.get("distance_from_high_pct"),
                            "volume_ratio": None,
                            "score": sig["score"],
                            "signal": sig["signal"], "strength": sig["strength"],
                            "signal_color": sig["color"], "signal_reasons": sig["reasons"],
                            "source": item.get("source"), "updated_at": datetime.now().isoformat(),
                        })
                    except Exception:
                        continue

        # Marcar moedas que estão no trending do CoinGecko (hype externo)
        for item in binance_results + extra_results:
            base = item.get("base_symbol", "").replace("USDT", "")
            tinfo = trending_map.get(base)
            if tinfo:
                item["is_trending"] = True
                item["trending_rank"] = tinfo.get("market_cap_rank")
                item["trending_name"] = tinfo.get("name")
                item["trending_slug"] = tinfo.get("slug")
            else:
                item["is_trending"] = False
                item["trending_rank"] = None
                item["trending_name"] = None
                item["trending_slug"] = None

        results = binance_results + extra_results
        results = self._analyze_hype(results, trending_map)
        results = self._sort_results(results, sort)
        self._cache = results
        self._cache_time = now
        self._save_signals_to_db(results)
        self._save_price_history(results)
        logger.info("Analisadas %d moedas (máx $%.2f, ordenação=%s)", len(results), max_price, sort)
        return results

    def _get_recent_history(self, symbol: str, limit: int = 30) -> List[float]:
        conn = get_db()
        c = conn.cursor()
        c.execute("""
            SELECT price FROM price_history
            WHERE REPLACE(symbol, '/', '') = ?
            ORDER BY recorded_at DESC LIMIT ?
        """, (symbol.replace("/", ""), limit))
        rows = c.fetchall()
        conn.close()
        return [float(r["price"]) for r in reversed(rows)]

    @staticmethod
    def _count_consecutive_rising(prices: List[float]) -> int:
        hours = 0
        for i in range(len(prices) - 1, 0, -1):
            if prices[i] > prices[i - 1]:
                hours += 1
            else:
                break
        return hours

    @staticmethod
    def _classify_hype(change_24h, change_1h, rsi, distance_from_high, trend_hours, oscillation,
                       is_trending=False):
        """Classifica o estágio do hype e avisa se já está tarde demais para entrar."""
        near_top = distance_from_high is not None and distance_from_high >= -HYPE_THRESHOLDS["distance_from_high_max"]
        overexp = rsi is not None and rsi >= HYPE_THRESHOLDS["rsi_overextended"]
        strong_24h = (change_24h or 0) >= HYPE_THRESHOLDS["hype_change_24h_min"]
        strong_1h = (change_1h or 0) >= HYPE_THRESHOLDS["hype_change_1h_min"]
        late = trend_hours >= HYPE_THRESHOLDS["trend_hours_late"]

        if (change_24h or 0) < -2:
            return "CORREÇÃO", "Preço em queda - fora do hype de alta", False
        if overexp and near_top and late:
            return "EXAUSTÃO", "Hype avançado: pode estar tarde demais para comprar (topo próximo)", True
        if strong_24h or strong_1h:
            if near_top and overexp:
                return "HYPE AVANÇADO", "Subida forte próxima do topo - risco de recompra tardia", True
            return "HYPE", "Tendência de alta forte - acompanhar possível reversão", False
        if (change_24h or 0) > 0:
            # Moeda em trending do CoinGecko reforça o estágio inicial como hype confirmado
            if is_trending:
                return "HYPE", "Em alta e em trending no CoinGecko - hype confirmado, ainda cedo", False
            return "INICIAL", "Tendência de alta inicial - ainda cedo no ciclo", False
        return "NEUTRO", "Sem tendência de alta clara", False

    def _analyze_hype(self, results: List[Dict], trending_map: Dict[str, Dict] = None) -> List[Dict]:
        trending_map = trending_map or {}
        for item in results:
            symbol = item["symbol"]
            base = symbol.replace("/", "").replace("USDT", "")
            tinfo = trending_map.get(base, {})
            is_trending = bool(tinfo)
            try:
                prices = self._get_recent_history(symbol)
                trend_hours = self._count_consecutive_rising(prices) if len(prices) >= 2 else 0
            except Exception:
                trend_hours = 0
            stage, message, warning = self._classify_hype(
                item.get("change_24h_pct"), item.get("change_1h_pct"),
                item.get("rsi"), item.get("distance_from_high_pct"),
                trend_hours, item.get("oscillation_pct"),
                is_trending=is_trending,
            )
            item["hype_stage"] = stage
            item["hype_message"] = message
            item["hype_warning"] = warning
            item["trend_hours"] = trend_hours
        return results

    def _sort_results(self, results: List[Dict], sort: str) -> List[Dict]:
        if sort == "change_24h":
            return sorted(results, key=lambda i: (i.get("change_24h_pct") or 0), reverse=True)
        if sort == "volume":
            return sorted(results, key=lambda i: (i.get("quote_volume_24h") or 0), reverse=True)
        if sort == "price":
            return sorted(results, key=lambda i: (i.get("price") or 0))
        # default: strength -> compra/venda mais forte primeiro
        signal_order = {"COMPRA": 0, "VENDA": 1, "NEUTRO": 2, "OBSERVAR": 3}

        def key(item):
            sig = item.get("signal", "NEUTRO")
            score = item.get("score", 0) or 0
            group = signal_order.get(sig, 99)
            if sig == "COMPRA":
                secondary = -score  # maior score = compra mais forte primeiro
            elif sig == "VENDA":
                secondary = score   # score mais negativo = venda mais forte primeiro
            else:
                secondary = 0
            return (group, secondary, -abs(item.get("change_24h_pct") or 0))

        return sorted(results, key=key)

    def _save_signals_to_db(self, results: List[Dict]):
        conn = get_db()
        c = conn.cursor()
        for item in results:
            c.execute("""
                INSERT OR REPLACE INTO signals_cache
                (symbol, signal, strength, score, rsi, change_24h, change_1h, price, updated_at,
                 high_24h, low_24h, oscillation_pct, distance_from_high_pct, volume_ratio,
                 hype_stage, hype_message, hype_warning, trend_hours, source, is_trending)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (item["symbol"], item["signal"], item["strength"], item.get("score", 0),
                  item.get("rsi"), item.get("change_24h_pct"), item.get("change_1h_pct"),
                  item.get("price"), item.get("updated_at"),
                  item.get("high_24h"), item.get("low_24h"), item.get("oscillation_pct"),
                  item.get("distance_from_high_pct"), item.get("volume_ratio"),
                  item.get("hype_stage"), item.get("hype_message"),
                  1 if item.get("hype_warning") else 0, item.get("trend_hours"),
                  item.get("source"), 1 if item.get("is_trending") else 0))
        conn.commit()
        conn.close()

    def _save_price_history(self, results: List[Dict]):
        conn = get_db()
        c = conn.cursor()
        ts = datetime.now().isoformat()
        for item in results:
            c.execute("INSERT INTO price_history (symbol, price, recorded_at) VALUES (?, ?, ?)",
                      (item["symbol"], item.get("price", 0), ts))
        conn.commit()
        conn.close()

crypto_analyzer = CryptoAnalyzer()

_background_thread = None
_background_running = False

def background_updater():
    global _background_running
    while _background_running:
        try:
            crypto_analyzer.fetch_and_analyze(force=True)
        except Exception as e:
            logger.error("Erro no background: %s", e)
        time.sleep(UPDATE_INTERVAL)

# ==================== ROTAS FLASK ====================

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/data")
def api_data():
    max_price = float(request.args.get("max_price", 5.0))
    force = request.args.get("force", "false").lower() == "true"
    sort = request.args.get("sort", "strength")
    if sort not in SORT_OPTIONS:
        sort = "strength"
    try:
        data = crypto_analyzer.fetch_and_analyze(max_price=max_price, force=force, sort=sort)
        return jsonify({
            "success": True, "total": len(data), "max_price_filter": max_price,
            "coins": data, "updated_at": datetime.now().isoformat(),
        })
    except Exception as e:
        logger.error("Erro /api/data: %s", e)
        return jsonify({"success": False, "error": str(e)}), 500

@app.route("/api/trending")
def api_trending():
    """Retorna as moedas que estão entrando em tendência (trending do CoinGecko)."""
    try:
        if not crypto_analyzer._cache:
            crypto_analyzer.fetch_and_analyze(force=True)
        trending = [
            c for c in (crypto_analyzer._cache or [])
            if c.get("is_trending")
        ]
        trending.sort(key=lambda i: (i.get("trending_rank") or 99999, i.get("symbol", "")))
        return jsonify({
            "success": True,
            "total": len(trending),
            "coins": trending,
            "updated_at": crypto_analyzer._cache_time.isoformat() if crypto_analyzer._cache_time else None,
        })
    except Exception as e:
        logger.error("Erro /api/trending: %s", e)
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/status")
def api_status():
    return jsonify({
        "system": "Crypto Trend System v3.0", "version": "3.0.0",
        "sources": ["Binance API", "CoinGecko API", "CoinGecko Trending", "OKX API", "Kraken API", "KuCoin API", "Bybit API"],
        "update_interval_seconds": UPDATE_INTERVAL,
        "last_update": crypto_analyzer._cache_time.isoformat() if crypto_analyzer._cache_time else None,
        "cached_coins": len(crypto_analyzer._cache) if crypto_analyzer._cache else 0,
    })

@app.route("/api/start-background")
def start_background():
    global _background_thread, _background_running
    if not _background_running:
        _background_running = True
        _background_thread = threading.Thread(target=background_updater, daemon=True)
        _background_thread.start()
        return jsonify({"success": True})
    return jsonify({"success": False, "message": "Já está rodando"})

# ==================== ROTAS DE DETALHES DA MOEDA ====================

@app.route("/coin/<symbol>")
def coin_detail(symbol):
    """Página de detalhes de uma moeda com gráfico histórico."""
    conn = get_db()
    c = conn.cursor()
    # Normalizar: remover barras para comparação (banco: BONK/USDT, URL: BONKUSDT)
    symbol_clean = symbol.replace("/", "")
    c.execute("SELECT * FROM signals_cache WHERE REPLACE(symbol, '/', '') = ?", (symbol_clean,))
    row = c.fetchone()
    db_symbol = row["symbol"] if row else symbol
    c.execute("""
        SELECT price, recorded_at FROM price_history
        WHERE REPLACE(symbol, '/', '') = ?
        ORDER BY recorded_at DESC
        LIMIT 100
    """, (symbol_clean,))
    history_rows = c.fetchall()
    conn.close()

    coin = dict(row) if row else None
    history = [
        {"price": r["price"], "recorded_at": r["recorded_at"]}
        for r in reversed(history_rows)
    ]
    return render_template("coin_detail.html", symbol=symbol, coin=coin, history=history)

@app.route("/portfolio/export")
def portfolio_export():
    """Exporta a carteira para CSV."""
    import csv, io
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM portfolio ORDER BY created_at DESC")
    rows = c.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["symbol", "name", "amount", "buy_price", "buy_date", "notes"])
    for row in rows:
        writer.writerow([row["symbol"], row["name"] or "", row["amount"],
                         row["buy_price"], row["buy_date"] or "", row["notes"] or ""])
    output.seek(0)

    from flask import Response
    return Response(
        output.read(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=carteira.csv"}
    )

# ==================== ROTAS DE CARTEIRA (PORTFÓLIO) ====================

@app.route("/portfolio")
def portfolio():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM portfolio ORDER BY created_at DESC")
    rows = c.fetchall()
    conn.close()
    holdings = []
    total_invested = 0.0
    total_current = 0.0
    for row in rows:
        symbol = row["symbol"]
        amount = row["amount"]
        buy_price = row["buy_price"]
        invested = amount * buy_price
        # Buscar preço atual do cache
        current_price = buy_price
        try:
            conn2 = get_db()
            c2 = conn2.cursor()
            c2.execute("SELECT price FROM signals_cache WHERE symbol = ?", (symbol,))
            row2 = c2.fetchone()
            conn2.close()
            if row2:
                current_price = row2["price"]
        except Exception:
            pass
        current_val = amount * current_price
        pnl = current_val - invested
        pnl_pct = (pnl / invested * 100) if invested > 0 else 0
        total_invested += invested
        total_current += current_val
        holdings.append({
            "id": row["id"], "symbol": symbol, "name": row["name"],
            "amount": amount, "buy_price": buy_price, "current_price": current_price,
            "invested": round(invested, 2), "current_value": round(current_val, 2),
            "pnl": round(pnl, 2), "pnl_pct": round(pnl_pct, 2),
            "buy_date": row["buy_date"], "notes": row["notes"],
        })
    total_pnl = total_current - total_invested
    total_pnl_pct = (total_pnl / total_invested * 100) if total_invested > 0 else 0
    return render_template("portfolio.html", holdings=holdings,
                           total_invested=round(total_invested, 2),
                           total_current=round(total_current, 2),
                           total_pnl=round(total_pnl, 2),
                           total_pnl_pct=round(total_pnl_pct, 2))

@app.route("/portfolio/add", methods=["POST"])
def portfolio_add():
    symbol = request.form.get("symbol", "").upper().strip()
    amount = float(request.form.get("amount", 0))
    buy_price = float(request.form.get("buy_price", 0))
    name = request.form.get("name", "")
    buy_date = request.form.get("buy_date", "")
    notes = request.form.get("notes", "")
    if not symbol or amount <= 0 or buy_price <= 0:
        return redirect(url_for("portfolio"))
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id FROM portfolio WHERE symbol = ?", (symbol,))
    existing = c.fetchone()
    if existing:
        # Atualizar: média ponderada de preço
        old_id = existing["id"]
        c.execute("SELECT amount, buy_price FROM portfolio WHERE id = ?", (old_id,))
        old = c.fetchone()
        old_amount = old["amount"]
        old_price = old["buy_price"]
        new_amount = old_amount + amount
        new_price = ((old_amount * old_price) + (amount * buy_price)) / new_amount
        c.execute("UPDATE portfolio SET amount = ?, buy_price = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                  (new_amount, new_price, old_id))
    else:
        c.execute("INSERT INTO portfolio (symbol, name, amount, buy_price, buy_date, notes) VALUES (?, ?, ?, ?, ?, ?)",
                  (symbol, name, amount, buy_price, buy_date, notes))
    conn.commit()
    conn.close()
    return redirect(url_for("portfolio"))

@app.route("/portfolio/edit/<int:item_id>", methods=["POST"])
def portfolio_edit(item_id):
    amount = float(request.form.get("amount", 0))
    buy_price = float(request.form.get("buy_price", 0))
    name = request.form.get("name", "")
    notes = request.form.get("notes", "")
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE portfolio SET amount = ?, buy_price = ?, name = ?, notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
              (amount, buy_price, name, notes, item_id))
    conn.commit()
    conn.close()
    return redirect(url_for("portfolio"))

@app.route("/portfolio/delete/<int:item_id>")
def portfolio_delete(item_id):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM portfolio WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    return redirect(url_for("portfolio"))

# ==================== INICIALIZAÇÃO ====================

if __name__ == "__main__":
    logger.info("Iniciando Crypto Trend System v3.0...")
    logger.info("Acesse: http://localhost:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
