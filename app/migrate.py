"""Create database tables once. Run as a Kubernetes Job: python -m app.migrate"""
from app.database import Base, engine
import app.models  # noqa: F401  (registers the claims table on Base)


def main():
    Base.metadata.create_all(bind=engine)
    print("migrations complete")


if __name__ == "__main__":
    main()