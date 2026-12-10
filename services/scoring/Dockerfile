# Scoring Lambda container image.
# Build from the repository root:  docker build -f services/scoring/Dockerfile -t scoring .
# AWS's official Lambda base image for Python 3.12 (includes the runtime and boto3).
FROM public.ecr.aws/lambda/python:3.12

# Runtime dependencies first, so this layer is cached when only the code changes.
COPY services/scoring/requirements.txt ${LAMBDA_TASK_ROOT}/requirements.txt
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt --target ${LAMBDA_TASK_ROOT} \
    && rm ${LAMBDA_TASK_ROOT}/requirements.txt

# Our code only: the shared package and the handler. No tests, docs or dev tools.
COPY src/pfp ${LAMBDA_TASK_ROOT}/pfp
COPY services/scoring/handler.py ${LAMBDA_TASK_ROOT}/

# module.function the Lambda runtime calls
CMD ["handler.handler"]
