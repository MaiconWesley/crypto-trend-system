# Crypto Trend System v3.0

Sistema de análise de tendências de criptomoedas com múltiplas APIs, banco SQLite e simulador de carteira.

## Funcionalidades

- Análise de tendências de criptos abaixo de $5.00 com volume significativo
- Múltiplas fontes de dados: Binance, CoinGecko, OKX, Kraken, KuCoin e Bybit
- Detecção de hype e exaustão de tendência (RSI, momentum, oscilação, distância do topo)
- Simulador de carteira (portfólio) com controle de lucro/prejuízo
- Exportação da carteira para CSV
- API REST (`/api/data`, `/api/trending`, `/api/status`)
- Interface web em Flask com templates

## Tecnologias

- Python 3
- Flask
- requests
- beautifulsoup4
- lxml
- SQLite

## Instalação

```bash
# Clone o repositório
git clone <URL_DO_REPOSITORIO>
cd crypto-trend-system

# Crie e ative um ambiente virtual
python -m venv venv
venv\Scripts\activate   # Windows
# ou
source venv/bin/activate  # Linux/Mac

# Instale as dependências
pip install -r requirements.txt

# Execute o sistema
python app.py
# ou
iniciar.bat   # Windows
```

Acesse: http://localhost:5000

## Estrutura

- `app.py` — aplicação Flask principal com coletores de API, indicadores e rotas
- `templates/` — templates HTML da interface
- `cache/` — cache de dados (gerado em runtime)
- `crypto_trend.db` — banco SQLite local (gerado em runtime)
- `requirements.txt` — dependências Python
- `iniciar.bat` — script de inicialização no Windows

## Licença

Livre para estudo e uso pessoal.
