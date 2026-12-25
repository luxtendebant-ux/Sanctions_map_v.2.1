# PPTM transport preflight — 25 December 2026

After digest_attachment prepare/verify and immediately before every Gmail send, run:

```powershell
python .codex/digest_transport.py <attachment-manifest.json> --register-user-mime
```

Deploy this helper from operations/local/digest_transport.py. On Windows the flag registers only HKCU\Software\Classes\.pptm Content Type as application/vnd.ms-powerpoint.presentation.macroEnabled.12. It does not change the default file association or require administrator access. The host previously returned no inferred type for .pptm, which can cause a generic application/octet-stream attachment.

A successful check binds the exact staged path, extension, size and SHA to the approved manifest and checks the host-inferred MIME. Use only its attachment_files result. An error blocks sending and preserves pending. A locally constructed MIME round trip alone does not check the uploader's filename-based type inference.

This preflight does not certify the remote connector's MIME. After an actual permitted target delivery, keep the mandatory Gmail SENT/raw MIME, filename, bytes, SHA, slide-order and final-slide checks. If the connector still changes the MIME, retain attachment_verification_pending and do not send a duplicate. Never send test or empty emails to verify this repair.

The operator accepted the already delivered digest as a one-off MIME exception on 25 December. That exception does not authorize generic MIME on future deliveries. No historical message is rebuilt or resent.
