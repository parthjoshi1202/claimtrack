import os
import sys
import boto3
from botocore.exceptions import ClientError

MODEL_ID = os.getenv(
    "BEDROCK_MODEL_ID",
    "us.anthropic.claude-3-5-haiku-20241022-v1:0",
)
REGION = os.getenv("AWS_REGION", "us-east-2")
PLAN_PATH = sys.argv[1] if len(sys.argv) > 1 else "tfplan.txt"
OUTPUT_PATH = sys.argv[2] if len(sys.argv) > 2 else "plan_review.md"

SYSTEM_PROMPT = """You are a senior AWS DevSecOps & FinOps reviewer inspecting a Terraform plan for the ClaimTrack project.

Project guardrails:
1. Strict $20/month AWS budget cap: flag any NAT Gateways (~$32/mo), KMS CMKs ($1/mo), multi-AZ RDS instances, oversized Fargate CPU/memory, or Container Insights charges.
2. Security & least privilege: flag wildcard IAM permissions (*), public S3 buckets, unrestricted 0.0.0.0/0 ingress on non-ALB ports, or unencrypted storage.
3. Reliability & rollback safety: check ECS circuit breaker settings, health check grace periods, and accidental stateful resource replacements/destructions (Aurora, ECR, S3).

Format your response concisely in Markdown with these exact sections:
- **Verdict:** (`APPROVE`, `APPROVE WITH NOTES`, or `CHANGES REQUESTED`) + 1-sentence summary.
- **Cost & FinOps Impact:** Bullet points on monthly cost impact against the $20/mo cap.
- **Security & Blast Radius:** Bullet points on IAM, networking, encryption, or stateful resource destruction risks.
- **Actionable Recommendations:** Concrete Terraform improvements (or "None — plan looks clean.")."""


def main() -> None:
    if not os.path.exists(PLAN_PATH):
        raise FileNotFoundError(f"Terraform plan file not found: {PLAN_PATH}")

    with open(PLAN_PATH, "r", encoding="utf-8") as f:
        plan_text = f.read().strip()

    if not plan_text or "No changes. Your infrastructure matches the configuration." in plan_text:
        review = (
            "### 🤖 Amazon Bedrock Terraform Plan Review\n\n"
            "- **Verdict:** `APPROVE` — No infrastructure changes detected in this pull request.\n"
            "- **Cost & FinOps Impact:** $0.00/month change.\n"
            "- **Security & Blast Radius:** None.\n"
            "- **Actionable Recommendations:** None."
        )
        with open(OUTPUT_PATH, "w", encoding="utf-8") as out:
            out.write(review)
        return

    max_chars = 35000
    if len(plan_text) > max_chars:
        plan_text = plan_text[:max_chars] + "\n\n... [Plan output truncated for token safety] ..."

    client = boto3.client("bedrock-runtime", region_name=REGION)

    try:
        response = client.converse(
            modelId=MODEL_ID,
            system=[{"text": SYSTEM_PROMPT}],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "text": f"Review the following `terraform plan` output:\n\n```hcl\n{plan_text}\n```"
                        }
                    ],
                }
            ],
            inferenceConfig={
                "maxTokens": 900,
                "temperature": 0.1,
            },
        )
        body = response["output"]["message"]["content"][0]["text"]
    except ClientError as exc:
        body = (
            f"⚠️ Bedrock review skipped due to AWS API error (`{exc.response['Error']['Code']}`): "
            f"{exc.response['Error']['Message']}"
        )

    header = "### 🤖 Amazon Bedrock Terraform Plan Review\n\n"
    footer = f"\n\n---\n*Model: `{MODEL_ID}` (`{REGION}`)*"
    with open(OUTPUT_PATH, "w", encoding="utf-8") as out:
        out.write(header + body.strip() + footer)


if __name__ == "__main__":
    main()