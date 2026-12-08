"""Gridfinity dimensions in meters shared by the baseplate and the other generators."""

# Gridfinity-Constants
GRIDFINITY_PITCH = 0.042
GRIDFINITY_CLEARANCE = 0.0005
GRIDFINITY_BASE_HEIGHT = 0.00475
BASEPLATE_JOIN_HEIGHT = 0.0004

# Geometry-Constants
BEVEL_OFFSET = 0.0075
BEVEL_SEGMENTS = 16
BEVEL_PROFILE = 0.5

# Baseplate-Constants
BASEPLATE_INSET_THICKNESS_1 = 0.00215
BASEPLATE_INSET_THICKNESS_2 = 0.0018
BASEPLATE_INSET_THICKNESS_3 = 0.0008

# Magnet-Constants
MAGNET_RADIUS = 0.00325
MAGNET_DEPTH = 0.0034
MAGNET_OFFSET_X = 0.013
MAGNET_OFFSET_Y = 0.013

# Custom property on a complete box and its baseplate: each holds the other object, so a duplicate loses the pairing.
EXPORT_PARTNER_KEY = "gridfinity_export_partner"
