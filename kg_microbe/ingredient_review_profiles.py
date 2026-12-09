"""Public selections shared by the lightweight command line and the ordinary MediaDive producer."""

JCM = "mediadive-1855-source-v2"
JCM_AND_WATER = "mediadive-1855-and-water-coordinates-v1"
JCM_AND_COMPOSED_WATER = "mediadive-1855-and-water-coordinates-v2"
JCM_WATER_AND_IRON = "mediadive-1855-water-and-ferrous-coordinates-v1"
JCM_WATER_IRON_AND_MATERIAL = "mediadive-1855-water-ferrous-and-material-coordinates-v1"
INPUT_MANIFEST = "mediadive-reviewed-ingredient-inputs-v1"
MATERIAL_PROFILES = (JCM_WATER_IRON_AND_MATERIAL, INPUT_MANIFEST)
IRON_PROFILES = (JCM_WATER_AND_IRON, *MATERIAL_PROFILES)
PROFILES = (JCM, JCM_AND_WATER, JCM_AND_COMPOSED_WATER, *IRON_PROFILES)
