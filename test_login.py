from kite_login import generate_session

print("Starting test_login.py...")

try:
    session = generate_session()
    print("Session generated successfully:")
    print(session)

except Exception as e:
    print("ERROR:")
    print(str(e))