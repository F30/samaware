from importlib.metadata import version

__version__ = version(__name__)

# pretalx permissions required to access all SamAware features
# TODO: Think about the required permissions
REQUIRED_PERMISSIONS = 'submission.orga_update_submission'
