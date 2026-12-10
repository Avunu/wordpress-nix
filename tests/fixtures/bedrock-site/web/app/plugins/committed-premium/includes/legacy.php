<?php
/**
 * Older vendored code, as premium plugins bundle it (wpcodebox2's scssphp, for one): an
 * implicitly nullable parameter, which PHP 8.4 deprecates. It parses, so the build's lint
 * must accept it.
 *
 * @package committed-premium
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

/**
 * Returns its argument.
 *
 * @param ArrayObject|null $env Anything.
 * @return ArrayObject|null
 */
function committed_premium_legacy( ArrayObject $env = null ) {
	return $env;
}
