"""Bấm đúp để bật máy chủ (chạy ngầm) và mở trang web. Đang chạy rồi thì chỉ mở trang web."""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server

server.launch(sys.argv[1:])
