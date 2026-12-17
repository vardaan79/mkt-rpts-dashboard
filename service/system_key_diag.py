import sys, hashlib, traceback
out = r"E:\CRM_Reports\mkt_rpts_dashboard\service\system_key_diag.txt"
lines = []
try:
    p = r"C:\Users\anand.prakash\Desktop\rajatverma_rsa.p8"
    data = open(p, "rb").read()
    lines.append(f"path={p}")
    lines.append(f"size={len(data)} sha256={hashlib.sha256(data).hexdigest()}")
    from cryptography import serialization
    key = serialization.load_pem_private_key(data, password=None)
    lines.append(f"loaded key type={type(key).__name__} size={key.key_size}")
    pub = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    lines.append(f"pub der sha256={hashlib.sha256(pub).hexdigest()}")
    fp = hashlib.sha256(pub).digest()
    lines.append(f"fp bytes={fp.hex()}")
    # what the connector would send
    import base64
    lines.append(f"public key fp (connector style)={base64.b64encode(fp).decode()}")
    lines.append(f"user={sys.env if False else ''}")
except Exception:
    lines.append("FAILED:\n" + traceback.format_exc())
with open(out, "w") as f:
    f.write("\n".join(lines))
