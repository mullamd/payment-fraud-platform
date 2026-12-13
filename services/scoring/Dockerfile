# Fraud backend container image: one image, three Lambda functions.
#   scoring Lambda    CMD handler.handler               (default below)
#   simulator Lambda  CMD simulator_handler.handler     (set by the fraud-processing stack)
#   agent Lambda      CMD agent_handler.handler         (set by the fraud-agent stack)
# Build from the repository root:  docker build -f services/scoring/Dockerfile -t scoring .
# AWS's official Lambda base image for Python 3.12 (includes the runtime and boto3).
FROM public.ecr.aws/lambda/python:3.12

# Install the newest OS package updates (security fixes) at build time instead of waiting
# for AWS to republish the base image. Amazon Linux 2023 locks updates to the image's release
# ("deterministic upgrades"), so --releasever=latest is needed to receive new fixes.
# The base image uses microdnf (as dnf). The first scan without this: 0 critical, 24 high,
# 23 medium, 7 low, all in OS packages (glibc, openssl, krb5, sqlite, rpm).
RUN dnf upgrade -y --releasever=latest && dnf clean all

# Runtime dependencies first, so this layer is cached when only the code changes.
COPY services/scoring/requirements.txt ${LAMBDA_TASK_ROOT}/requirements.txt
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt --target ${LAMBDA_TASK_ROOT} \
    && rm ${LAMBDA_TASK_ROOT}/requirements.txt

# Our code only: the shared package and the three entry points. No tests, docs or dev tools.
COPY src/pfp ${LAMBDA_TASK_ROOT}/pfp
COPY services/scoring/handler.py ${LAMBDA_TASK_ROOT}/
COPY services/simulator/simulator_handler.py ${LAMBDA_TASK_ROOT}/
COPY services/agent/agent_handler.py ${LAMBDA_TASK_ROOT}/

# module.function the Lambda runtime calls
CMD ["handler.handler"]
