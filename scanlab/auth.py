import base64
import hashlib
import hmac
import os
import secrets
import time

COOKIE = 'scanlab_session'

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 600000).hex()

def verify_password(password):
    expected = os.environ['SCANLAB_PASSWORD_HASH']
    salt = expected.split(':')[0]
    return hmac.compare_digest(password_hash(password, salt), expected)

def token():
    payload = f'{int(time.time()) + 28800}.{secrets.token_hex(16)}'
    signature = hmac.new(os.environ['SCANLAB_SESSION_SECRET'].encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + '.' + signature

def valid(value):
    try:
        expiry, nonce, signature = value.split('.')
        payload = expiry + '.' + nonce
        expected = hmac.new(os.environ['SCANLAB_SESSION_SECRET'].encode(), payload.encode(), hashlib.sha256).hexdigest()
        return int(expiry) > time.time() and hmac.compare_digest(expected, signature)
    except (ValueError, AttributeError, TypeError):
        return False
