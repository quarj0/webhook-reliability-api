FROM certbot/dns-cloudflare@sha256:bdc6f1fc86e60a534cafb5720b507b1534445662b900e8265a1fb293bd5d97fc
COPY renew.py /renew.py
ENTRYPOINT ["python", "-u", "/renew.py"]
CMD []
