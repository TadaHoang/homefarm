# Homefarm Dashboard (Demo multi-level)

## Công nghệ
- Backend: Python + Flask + SQLite
- Frontend: Bootstrap 5 + Chart.js + JavaScript
- Dữ liệu demo: seed từ file CSV trong thư mục `data/` (đã export từ Excel bạn gửi)

## Cách chạy (Mac / Terminal)

Giả sử project được giải nén vào đúng thư mục bạn đang dùng:
```bash
cd Documents/Homefarm/homefarm_dashboard_demo
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Mở trình duyệt: http://127.0.0.1:5000/login

## Tài khoản demo (mật khẩu đều là 123)
- TP Miền Bắc: `tp_north`
- TP Miền Nam: `tp_south`
- QLV vùng: `qlv_hn2` (hoặc `qlv_hn1`, `qlv_hn3`, `qlv_hn4`, `qlv_hpo`, `qlv_hcm1`)
- Cửa hàng: username là mã cửa hàng viết thường, ví dụ `hf089`

## Reset dữ liệu demo
Nếu muốn tạo lại dữ liệu demo (random nhưng ổn định theo mã CH):
```bash
HOMEFARM_RESET_DEMO=1 python app.py
```

## Deploy on Render (quick)
- Build Command: `pip install -r requirements.txt`
- Start Command: `gunicorn -w 2 -b 0.0.0.0:$PORT wsgi:app`

### Local run
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
HOMEFARM_RESET_DEMO=1 python3 app.py
```


## Deploy nhanh trên Render (free)
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn -w 1 -b 0.0.0.0:$PORT wsgi:app`

Gợi ý: Set ENV `HOMEFARM_SECRET` để đổi secret key (khuyến nghị).
