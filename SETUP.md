```bash
mkdir -p src/cognify_ai/app/{api,models,schemas,services,repositories,core}

touch src/cognify_ai/app/{__init__,main,config,database,dependencies,exceptions,middleware}.py
```

### 1. Install AWS CLI
```bash
sudo pacman -S aws-cli
aws --version
```

### 2. Configure AWS CLI for Floci
```bash
set -gx AWS_ACCESS_KEY_ID test
set -gx AWS_SECRET_ACCESS_KEY test
set -gx AWS_DEFAULT_REGION us-east-1
```

### 3. Test S3
```bash
# Create bucket
aws s3 mb s3://cognify-ai --endpoint-url http://localhost:4566

# List buckets
aws s3 ls --endpoint-url http://localhost:4566

# Upload
echo "Hello Cognify AI" > hello.txt
aws s3 cp hello.txt s3://cognify-ai/hello.txt --endpoint-url http://localhost:4566

# Download
aws s3 cp s3://cognify-ai/hello.txt downloaded.txt --endpoint-url http://localhost:4566
```