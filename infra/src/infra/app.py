"""CDK entry point. Running this module synthesizes the production stack."""

from infra.stack import create_app


def main() -> None:
    """Synthesize CloudFormation for the production stack."""
    create_app().synth()


if __name__ == "__main__":
    main()
