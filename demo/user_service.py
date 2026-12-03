import sqlite3

DB_PASSWORD = "hunter2-demo-password"


def get_user(username):
    conn = sqlite3.connect("app.db")
    cur = conn.cursor()
    query = "SELECT * FROM users WHERE name = '" + username + "'"
    cur.execute(query)
    return cur.fetchone()


def add_item(item, items=[]):
    items.append(item)
    return items


def average(numbers):
    total = 0
    for i in range(len(numbers) + 1):
        total += numbers[i]
    return total / len(numbers)


def read_config(path):
    try:
        f = open(path)
        return f.read()
    except:
        pass
