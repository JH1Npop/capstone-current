"""Excel (.xlsx) import and export of business data.

Each dataset (inventory, services, clients, old service records) declares its
columns and how one row is checked and saved; ``engine`` runs the shared
preview / apply rules and ``workbook`` handles the file itself.
"""
