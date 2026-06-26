import urllib.parse
from src.main import parse_launch_url, PlaybackSession

def test_parse_launch_url_standard():
    url = "clickplayer://?enrolled=Student_Ahmed&token=TokenXYZ123&url=https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4"
    session = parse_launch_url(url)
    assert session.student_id == "Student_Ahmed"
    assert session.token == "TokenXYZ123"
    assert session.stream_url == "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4"

def test_parse_launch_url_trailing_slash():
    url = "clickplayer:///?enrolled=Student_Ahmed&token=TokenXYZ123&url=https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4/"
    session = parse_launch_url(url)
    assert session.student_id == "Student_Ahmed"
    assert session.token == "TokenXYZ123"
    assert session.stream_url == "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4"

def test_parse_launch_url_encoded():
    url = "clickplayer://%3Fenrolled%3DStudent_Ahmed%26token%3DTokenXYZ123%26url%3Dhttps%3A%2F%2Fcommondatastorage.googleapis.com%2Fgtv-videos-bucket%2Fsample%2FForBiggerBlazes.mp4"
    session = parse_launch_url(url)
    assert session.student_id == "Student_Ahmed"
    assert session.token == "TokenXYZ123"
    assert session.stream_url == "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4"

def test_parse_launch_url_quotes_and_spaces():
    url = '  "clickplayer://?enrolled=Student_Ahmed&token=TokenXYZ123&url=https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4/"  '
    session = parse_launch_url(url)
    assert session.student_id == "Student_Ahmed"
    assert session.token == "TokenXYZ123"
    assert session.stream_url == "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4"

def test_parse_launch_url_invalid():
    url = "http://google.com"
    session = parse_launch_url(url)
    assert session.student_id == ""
    assert session.token == ""
    assert session.stream_url is None

def test_decrypt_laravel_response():
    from src.content_parser import decrypt_laravel_response
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad
    import base64
    import json


    test_data = {"title": "Test Video", "watermark": "Test Watermark"}
    key = b"abcdefghijklmnopqrstuvwxyz123456"
    iv = b"1234567890123456"
    cipher = AES.new(key, AES.MODE_CBC, iv=iv)
    encrypted_bytes = cipher.encrypt(pad(json.dumps(test_data).encode('utf-8'), AES.block_size))
    payload = iv + encrypted_bytes
    encrypted_str = base64.b64encode(payload).decode('utf-8')

    decrypted = decrypt_laravel_response(encrypted_str)
    assert decrypted == test_data

def test_parse_launch_url_token_with_plus():
    url = "clickplayer://?token=Yj3m4I9Jls+RTPJ3kCF8NxrRxFi6AZuJsa48ZdFc8u0BRNM9F9Kf/b1dAxP16dirjW1JZwixKAoacX7Ytss2QEET+3IxlMl1NyZIZAYo883G6/o7V8v2/Jx4xettMKvnkYC3rV0U//0TKAIZkBqgok2dwkGnKBIowGxT2fj0OSoQ/LIrMFR9PqbdglSq8D7Q"
    session = parse_launch_url(url)
    assert session.token == "Yj3m4I9Jls+RTPJ3kCF8NxrRxFi6AZuJsa48ZdFc8u0BRNM9F9Kf/b1dAxP16dirjW1JZwixKAoacX7Ytss2QEET+3IxlMl1NyZIZAYo883G6/o7V8v2/Jx4xettMKvnkYC3rV0U//0TKAIZkBqgok2dwkGnKBIowGxT2fj0OSoQ/LIrMFR9PqbdglSq8D7Q"
