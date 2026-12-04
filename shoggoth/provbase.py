"""What Shoggoth 5.0 beta called enginebase. An engine's own code written against it (`import provbase`,
`class Provider(provbase.GenericProvider)`, `provbase.ProviderError`) keeps working: this is the same module under its old names."""
import sys

import enginebase

enginebase.GenericProvider = enginebase.GenericEngine
enginebase.ProviderError = enginebase.EngineError
sys.modules[__name__] = enginebase
