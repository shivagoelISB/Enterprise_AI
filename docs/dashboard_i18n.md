# Dashboard i18n and RTL QA Checklist

Use this checklist when changing dashboard UI text or layout.

- Switch between English and Arabic using the dashboard language selector and refresh the page; the selected language should persist.
- Confirm `<html lang>` and `<html dir>` update to `en/ltr` and `ar/rtl`.
- Check sidebar navigation, chat controls, filters, tabs, cards, tables, drawers, and source cards in both directions.
- Prefer logical Tailwind classes such as `text-start`, `text-end`, `ms-*`, `me-*`, `ps-*`, `pe-*`, `start-*`, and `end-*`.
- Keep API field names, enum values, IDs, metric keys, and backend payloads untranslated.
- Verify Arabic text uses IBM Plex Sans Arabic or Noto Sans Arabic and does not clip in compact cards or table headers.
- Confirm chart/table labels remain readable and numeric values stay aligned with their columns.
