"""
WSGI config para Crypto Trend System no PythonAnywhere.

Este arquivo é o ponto de entrada que o PythonAnywhere usa para servir
a aplicação Flask. Substitua 'seu_usuario' pelo seu usuário do PythonAnywhere
no caminho abaixo (ou deixe como está, que o BASE_DIR do app.py já resolve
o caminho automaticamente).
"""
import sys
import os

# Adiciona o diretório do projeto ao path (ajuste se necessário)
# O PythonAnywhere costuma alojar o projeto em /home/<usuario>/<nome-do-projeto>
project_home = os.path.dirname(os.path.abspath(__file__))
if project_home not in sys.path:
    sys.path.insert(0, project_home)

# Importa a aplicação Flask do app.py
from app import app as application

# Opcional: logging para debug no error log do PythonAnywhere
import logging
logging.basicConfig(stream=sys.stderr)
