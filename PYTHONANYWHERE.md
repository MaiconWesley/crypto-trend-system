# Deploy no PythonAnywhere - Crypto Trend System v3.0

Este guia te mostra como subir este projeto (Flask + SQLite) gratuitamente no PythonAnywhere.

## 1. Crie a conta no PythonAnywhere

- Acesse https://www.pythonanywhere.com/
- Crie uma conta gratuita (Beginner account)

## 2. Envie o código para o PythonAnywhere

No console bash do PythonAnywhere:

```bash
# Clone do GitHub (substitua pelo seu usuário/repo)
git clone https://github.com/SEU_USUARIO/crypto-trend-system.git
cd crypto-trend-system
```

Ou, se preferir, envie os arquivos manualmente pela aba "Files" do painel.

## 3. Crie o ambiente virtual (venv)

No console bash do PythonAnywhere, dentro da pasta do projeto:

```bash
# Versão do Python (ajuste se houver outra disponível)
python3 -m venv venv

# Ative o ambiente
source venv/bin/activate

# Instale as dependências
pip install -r requirements.txt
```

## 4. Configure o Web App no painel

1. No painel do PythonAnywhere, vá em **Web** → **Add a new web app**
2. Escolha **Manual configuration** (não escolher Flask automaticamente)
3. Escolha a versão do Python (ex: 3.10)
4. Clique em Next e conclua a criação

## 5. Aponte o WSGI para o seu projeto

1. Vá em **Web** → clique no seu web app
2. Na seção **Code**, procure o link do arquivo WSGI (algo como `/var/www/seu_usuario_pythonanywhere_com_wsgi.py`)
3. Clique no link e substitua todo o conteúdo pelo conteúdo do arquivo `wsgi.py` deste repositório
4. Salve

## 6. Configure o source directory e o working directory

No painel Web do seu app:

- **Source code**: `/home/seu_usuario/crypto-trend-system` (caminho real no PythonAnywhere)
- **Working directory**: `/home/seu_usuario/crypto-trend-system`

## 7. Defina variáveis de ambiente (opcional, recomendado)

Na seção de variáveis de ambiente do web app no painel:

```
SECRET_KEY=uma_chave_secreta_qualquer_mais_long_aqui
```

## 8. Atualize o web app

Clique no botão verde **Reload** (ou **Update**) no painel Web para aplicar as mudanças.

## 9. Acesse sua aplicação

Sua aplicação estará disponível em:

```
https://seu_usuario.pythonanywhere.com
```

## Notas importantes

- O banco SQLite (`crypto_trend.db`) será criado automaticamente na primeira execução.
- O plano gratuito do PythonAnywhere permite **apenas 1 web app** e o domínio será `seu_usuario.pythonanywhere.com`.
- No plano gratuito, o web app pode hibernar se não receber visitas por um tempo (demora alguns segundos para "acordar" novamente).
- Para renovar o plano gratuito, faça login no painel a cada 3 meses.

## Comandos úteis no console bash do PythonAnywhere

```bash
cd ~/crypto-trend-system
source venv/bin/activate
python app.py   # só para testar localmente no console, não para produção
```

Em produção, o PythonAnywhere gerencia o servidor via WSGI; não rode `app.run()`.
