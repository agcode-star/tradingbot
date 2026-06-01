from kite_login import get_authenticated_client

print("Starting test_profile.py...")

try:
    kite = get_authenticated_client()
    profile = kite.profile()

    print("Profile fetched successfully:")
    print(profile)

except Exception as e:
    print("ERROR:")
    print(str(e))