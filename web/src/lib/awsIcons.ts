/**
 * AWS Architecture Icon resolution (DESIGN_V2_SPEC Section 3, pack 04302026).
 * Data + lookup only — the <AwsIcon> component lives in components/AwsIcon.tsx.
 *
 * Two families, never mixed at one hierarchy level:
 * - "service": filled colour-coded squares — topology nodes, Services matrix.
 * - "resource": line-art — table rows, drawer headers, chips, service rail.
 */

const serviceUrls = import.meta.glob('../assets/aws-icons/service/*.svg', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>

const resourceUrls = import.meta.glob('../assets/aws-icons/resource/*.svg', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>

function byBasename(urls: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [path, url] of Object.entries(urls)) {
    const base = path.split('/').pop()?.replace(/\.svg$/, '')
    if (base) out[base] = url
  }
  return out
}

const SERVICE = byBasename(serviceUrls)
const RESOURCE = byBasename(resourceUrls)

/** resource_type → resource-family asset (types without a 1:1 official icon
 *  map to the closest honest glyph in the same family; see README). */
const RESOURCE_ALIAS: Record<string, string> = {
  'db-snapshot': 'database',
  'db-cluster-snapshot': 'database',
  'db-subnet-group': 'database',
  'aws-service': 'cidr', // synthetic reachability peer — internet-ish glyph
}

/** resource_type → owning service key, for family="service" lookups. */
const TYPE_SERVICE: Record<string, string> = {
  instance: 'ec2',
  image: 'ec2',
  eip: 'ec2',
  'security-group': 'ec2',
  volume: 'ebs',
  snapshot: 'ebs',
  vpc: 'vpc',
  subnet: 'vpc',
  'route-table': 'vpc',
  'internet-gateway': 'vpc',
  'nat-gateway': 'vpc',
  'vpc-endpoint': 'vpc',
  'vpc-peering': 'vpc',
  'vpn-gateway': 'vpn',
  'transit-gateway': 'tgw',
  'tgw-attachment': 'tgw',
  'network-acl': 'vpc',
  eni: 'vpc',
  'load-balancer': 'elb',
  'target-group': 'elb',
  listener: 'elb',
  'auto-scaling-group': 'asg',
  'launch-template': 'asg',
  'db-instance': 'rds',
  'db-cluster': 'rds',
  'db-snapshot': 'rds',
  'db-cluster-snapshot': 'rds',
  'db-subnet-group': 'rds',
  function: 'lambda',
  bucket: 's3',
  role: 'iam',
  'instance-profile': 'iam',
  'iam-user': 'iam',
  'iam-group': 'iam',
  'iam-policy': 'iam',
  // --- full-collection expansion ---
  'eks-cluster': 'eks',
  'eks-nodegroup': 'eks',
  'fargate-profile': 'eks',
  'ecs-cluster': 'ecs',
  'ecs-service': 'ecs',
  'ecr-repository': 'ecr',
  'beanstalk-application': 'elasticbeanstalk',
  'beanstalk-environment': 'elasticbeanstalk',
  'apprunner-service': 'apprunner',
  'dynamodb-table': 'dynamodb',
  'elasticache-cluster': 'elasticache',
  'elasticache-replication-group': 'elasticache',
  'redshift-cluster': 'redshift',
  'opensearch-domain': 'es',
  'efs-file-system': 'efs',
  'efs-mount-target': 'efs',
  'sqs-queue': 'sqs',
  'sns-topic': 'sns',
  'kinesis-stream': 'kinesis',
  'msk-cluster': 'kafka',
  'cloudfront-distribution': 'cloudfront',
  'route53-hosted-zone': 'route53',
  'api-gateway-rest': 'apigateway',
  'api-gateway-http': 'apigateway',
  'waf-web-acl': 'wafv2',
  'global-accelerator': 'globalaccelerator',
  'org-account': 'organizations',
  'org-unit': 'organizations',
  'scp-policy': 'organizations',
  'classic-load-balancer': 'elb',
  'kms-key': 'kms',
  secret: 'secretsmanager',
  'cloudwatch-alarm': 'cloudwatch',
  'log-group': 'cloudwatch',
  'config-rule': 'config',
  'config-recorder': 'config',
  'bedrock-custom-model': 'bedrock',
  'bedrock-provisioned-throughput': 'bedrock',
  'bedrock-agent': 'bedrock',
}

/** service key → representative resource-family asset (for the rail). */
const SERVICE_RESOURCE_REP: Record<string, string> = {
  ec2: 'instance',
  vpc: 'vpc',
  s3: 'bucket',
  iam: 'role',
  lambda: 'function',
  rds: 'db-instance',
  elb: 'load-balancer',
  asg: 'auto-scaling-group',
  ebs: 'volume',
  network: 'cidr',
  'account-config': 'account-config',
}

/** service-status node names / Phase 5 service keys → service-family asset.
 *  Services only exist as Architecture (filled) icons — AWS publishes no
 *  line-art family for whole services. */
const SERVICE_STATUS: Record<string, string> = {
  guardduty: 'guardduty',
  'amazon guardduty': 'guardduty',
  config: 'config',
  'aws config': 'config',
  cloudtrail: 'cloudtrail',
  'aws cloudtrail': 'cloudtrail',
  securityhub: 'securityhub',
  'security hub': 'securityhub',
  'aws security hub': 'securityhub',
  inspector: 'inspector',
  'amazon inspector': 'inspector',
  'access-analyzer': 'iam',
  accessanalyzer: 'iam',
  'iam access analyzer': 'iam',
}

const HUMAN: Record<string, string> = {
  instance: 'EC2 instance',
  volume: 'EBS volume',
  snapshot: 'EBS snapshot',
  image: 'AMI',
  eni: 'Network interface',
  eip: 'Elastic IP',
  'security-group': 'Security group',
  vpc: 'VPC',
  subnet: 'Subnet',
  'route-table': 'Route table',
  'internet-gateway': 'Internet gateway',
  'nat-gateway': 'NAT gateway',
  'vpc-endpoint': 'VPC endpoint',
  'vpc-peering': 'VPC peering connection',
  'vpn-gateway': 'VPN gateway',
  'tgw-attachment': 'Transit gateway attachment',
  'transit-gateway': 'Transit gateway',
  'network-acl': 'Network ACL',
  'load-balancer': 'Load balancer',
  'target-group': 'Target group',
  listener: 'Listener',
  'auto-scaling-group': 'Auto Scaling group',
  'launch-template': 'Launch template',
  'db-instance': 'RDS instance',
  'db-cluster': 'RDS cluster',
  'db-snapshot': 'RDS snapshot',
  'db-cluster-snapshot': 'RDS cluster snapshot',
  'db-subnet-group': 'RDS subnet group',
  function: 'Lambda function',
  bucket: 'S3 bucket',
  role: 'IAM role',
  'instance-profile': 'Instance profile',
  cidr: 'CIDR block',
  ip: 'IP address',
  'aws-service': 'AWS service endpoint',
  'service-status': 'AWS service',
  ec2: 'Amazon EC2',
  s3: 'Amazon S3',
  iam: 'AWS IAM',
  lambda: 'AWS Lambda',
  rds: 'Amazon RDS',
  elb: 'Elastic Load Balancing',
  asg: 'EC2 Auto Scaling',
  ebs: 'Amazon EBS',
  network: 'Network',
  'account-config': 'Account configuration',
  guardduty: 'Amazon GuardDuty',
  config: 'AWS Config',
  cloudtrail: 'AWS CloudTrail',
  securityhub: 'AWS Security Hub',
  inspector: 'Amazon Inspector',
  'access-analyzer': 'IAM Access Analyzer',
  accessanalyzer: 'IAM Access Analyzer',
  // --- full-collection expansion ---
  'iam-user': 'IAM user',
  'iam-group': 'IAM group',
  'iam-policy': 'IAM policy',
  'eks-cluster': 'EKS cluster',
  'eks-nodegroup': 'EKS node group',
  'fargate-profile': 'Fargate profile',
  'ecs-cluster': 'ECS cluster',
  'ecs-service': 'ECS service',
  'ecr-repository': 'ECR repository',
  'beanstalk-application': 'Beanstalk application',
  'beanstalk-environment': 'Beanstalk environment',
  'apprunner-service': 'App Runner service',
  'dynamodb-table': 'DynamoDB table',
  'elasticache-cluster': 'ElastiCache cluster',
  'elasticache-replication-group': 'ElastiCache replication group',
  'redshift-cluster': 'Redshift cluster',
  'opensearch-domain': 'OpenSearch domain',
  'efs-file-system': 'EFS file system',
  'efs-mount-target': 'EFS mount target',
  'sqs-queue': 'SQS queue',
  'sns-topic': 'SNS topic',
  'kinesis-stream': 'Kinesis stream',
  'msk-cluster': 'MSK cluster',
  'cloudfront-distribution': 'CloudFront distribution',
  'route53-hosted-zone': 'Route 53 hosted zone',
  'api-gateway-rest': 'API Gateway (REST)',
  'api-gateway-http': 'API Gateway (HTTP)',
  'waf-web-acl': 'WAF web ACL',
  'global-accelerator': 'Global Accelerator',
  'org-account': 'Organizations account',
  'org-unit': 'Organizational unit',
  'scp-policy': 'Service control policy',
  'classic-load-balancer': 'Classic load balancer',
  'kms-key': 'KMS key',
  secret: 'Secret',
  'cloudwatch-alarm': 'CloudWatch alarm',
  'log-group': 'Log group',
  'config-rule': 'Config rule',
  'config-recorder': 'Config recorder',
  'bedrock-custom-model': 'Bedrock custom model',
  'bedrock-provisioned-throughput': 'Bedrock provisioned throughput',
  'bedrock-agent': 'Bedrock agent',
}

export type AwsIconFamily = 'service' | 'resource'

export function humanLabel(type: string): string {
  return HUMAN[type.toLowerCase()] ?? type
}

export function awsIconUrl(
  type: string,
  family: AwsIconFamily,
  name?: string,
): string | undefined {
  const key = type.toLowerCase()
  // service-status nodes carry their identity in the NAME (e.g. "GuardDuty").
  // Services only ship as filled Architecture icons, in either family.
  if (key === 'service-status' || SERVICE_STATUS[key]) {
    const statusKey = SERVICE_STATUS[key] ?? SERVICE_STATUS[(name ?? '').toLowerCase()]
    return statusKey ? SERVICE[statusKey] : undefined
  }
  if (family === 'service') {
    return SERVICE[key] ?? SERVICE[TYPE_SERVICE[key] ?? '']
  }
  // resource family: line-art when we have it, else the representative resource
  // icon for the service, else fall back to the filled service icon (better a
  // correct filled square than a blank/initials for the new service types).
  return (
    RESOURCE[RESOURCE_ALIAS[key] ?? key] ??
    RESOURCE[SERVICE_RESOURCE_REP[key] ?? ''] ??
    SERVICE[key] ??
    SERVICE[TYPE_SERVICE[key] ?? '']
  )
}

/** Best-effort resource_type from a node id/ARN — for surfaces that only
 *  carry ids (Advisor resource chips). Returns undefined when unsure; the
 *  caller gets the labelled fallback, never a wrong icon. */
export function typeFromId(id: string): string | undefined {
  if (id.startsWith('arn:aws:s3:::')) return 'bucket'
  const patterns: [RegExp, string][] = [
    [/:instance\//, 'instance'],
    [/:volume\//, 'volume'],
    [/:snapshot\//, 'snapshot'],
    [/:image\//, 'image'],
    [/:network-interface\//, 'eni'],
    [/:elastic-ip\//, 'eip'],
    [/:security-group\//, 'security-group'],
    [/:vpc\//, 'vpc'],
    [/:subnet\//, 'subnet'],
    [/:route-table\//, 'route-table'],
    [/:internet-gateway\//, 'internet-gateway'],
    [/:natgateway\//, 'nat-gateway'],
    [/:vpc-endpoint\//, 'vpc-endpoint'],
    [/:vpc-peering-connection\//, 'vpc-peering'],
    [/:network-acl\//, 'network-acl'],
    [/:loadbalancer\//, 'load-balancer'],
    [/:targetgroup\//, 'target-group'],
    [/:autoScalingGroup:/, 'auto-scaling-group'],
    [/:launch-template\//, 'launch-template'],
    [/:db:/, 'db-instance'],
    [/:cluster:/, 'db-cluster'],
    [/:function:/, 'function'],
    [/:role\//, 'role'],
    [/:instance-profile\//, 'instance-profile'],
  ]
  for (const [re, type] of patterns) if (re.test(id)) return type
  return undefined
}
