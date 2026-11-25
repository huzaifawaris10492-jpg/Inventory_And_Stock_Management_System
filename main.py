from data import transactions, demo_transactions, physical_stock
from transactions import process_all
from dashboard import print_reports, generate_inventory_dashboard


def main():
    history = process_all(transactions + demo_transactions)
    print_reports(history, physical_stock)
    generate_inventory_dashboard(history, physical_stock)


if __name__ == "__main__":
    main()
